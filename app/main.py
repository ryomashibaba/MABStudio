"""MAB Studio Windows GUI. Offline-first SOURCE editing and opt-in Education placement."""
from __future__ import annotations
import copy
import json
import os
import gc
import uuid
from pathlib import Path
from datetime import datetime, timezone
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk, scrolledtext

from app.core import (
    BASELINE_SHA, V11_ENGINE_SHA, PROJECT_ENGINE_SHAS, DEFAULT_BRANCH, EngineManager, StudioError, ModelCancelled,
    ask_llm, branch_sha, compatibility_check, llm_models, unload_local_model, verify_loaded_model, run_bridge, atomic_json, expand_generated_canvas_bounds, node_binary
)
from app.preview import VoxelPreview
from app.native_viewer import NativeViewerError, NativeVoxelPreview, native_dependencies_available
from app.windows_dpi import enable_windows_dpi_awareness
from app.preferences import read_local_choice, save_local_choice
from app.model_catalog import read_model_catalog, describe_model
from app.model_advisor import (GIB, compare_models, default_installed_model,
                               hardware_text, inspect_hardware)
from app.project_io import (export_verified_source, save_unapproved_draft,
                            read_unapproved_draft, restore_previous_draft)
from app.v11_source_import import read_external_b143_source
from app.v11_watch import (newest_v11_ready_source, newest_v11_ready_run,
                           sync_v11_github_ready_source)
from app.v11_versions import V11Versions, latest_v11_commit
from app.v11_run_import import read_run as read_v11_run
from app.generic_run_import import (read_generic_run, validate_generic_review_note,
                                    RECEIPT_NAME as GENERIC_RECEIPT_NAME)
from app.generic_generation import (normalize_xyz, prepare_generic, run_prepared_generic,
                                    format_generic_brief, validate_generic_brief,
                                    generic_hold_message,
                                    generic_studio_approval_environment)
from app.v11_studio_generation import (MODEL as V11_STUDIO_MODEL,
                                       V11GenerationError,
                                       run_new_generation as run_v11_studio_generation)
from app.v11_review import read_review as read_v11_review
from app.diagnostics import check_local_setup, readiness_text
from app.education import import_b134_readback, parse_probe_coordinates, run_education_readonly
from app.education_build import (build_payload, run_education_build,
                                 EducationBuildSession, FORMAL_ART_ADOPTION_VERIFIED,
                                 ART_ADOPTION_HOLD)
from app.examples import example_library
from app.revisions import (GENERIC_AUTHORING_MODE, RevisionStore, compare_scenes, diff_preview_scene,
                           describe_design_changes, normalize_edit_scope,
                           assert_changes_within_scope, assert_prepared_edit_scope)
from app.terrain import inspect_mcworld, read_mcworld_terrain, create_overlay_scene
from app.terrain_context import add_terrain_context
from app.source_composition import compose_sources
from app.detail_edit import MATERIALS as DETAIL_MATERIALS, edit_detail


class Studio(tk.Tk):
    def __init__(self):
        enable_windows_dpi_awareness()
        super().__init__()
        self.title('MAB Studio — Minecraft Education 建築AI')
        if os.environ.get('MAB_STUDIO_ONE_CLICK_FALLBACK') == '1':
            self.title('MAB Studio — 安全プレビュー（軽量3D・ネイティブ準備未完了）')
        self.geometry('1210x880')
        self.minsize(1020, 840)
        self.configure(bg='#e9eef5')
        self.manager = EngineManager()
        self.v11_versions = V11Versions(self.manager.root / 'v11-versions')
        self._v11_latest_candidate = None
        self._v11_run_ready = None
        self._v11_seen_run_sha = ''
        self.pending_sha = None
        self.pending_events = queue.Queue()
        self.busy = False
        self.scene = None
        self.design = None
        self.history = RevisionStore(self.manager.root / 'projects')
        self.current_snapshot = None
        self.delta = None
        # Includes both revisions and newly generated designs. B143 PASS is
        # not approval: the user must see the 3D building before committing.
        self.pending_revision = None  # in-memory DRAFT; NEVER a committed history state
        self._generic_prepared_request = None
        self.edit_scope = None  # visual voxel cube selected in the native preview
        # SOURCE-rejected AI output is held only in memory for explicit one-shot
        # repair. Never save or preview it as an approved B143 model.
        self.failed_generation = None
        # One visible Design click allows at most one sequential AI repair after
        # a *B143 SOURCE* refusal. Never retry model/transport failures.
        self.auto_repair_invalid_generation = True
        self._education_running = False
        self._education_building = False
        self._education_cancel = threading.Event()
        self._education_session = EducationBuildSession()
        self._active_cancel_event = None
        self._closed = False
        self._startup_draft_offer_shown = False
        self._section_after = None
        self.terrain = None
        self.terrain_archive = None
        self.terrain_report = None
        self.view_mode = tk.StringVar(value='作品のみ')
        self.detail_mode = tk.StringVar(value='なめらか（全体）')
        self.section_enabled = tk.BooleanVar(value=False)
        self.section_level = tk.IntVar(value=0)
        self.section_axis = tk.StringVar(value='Y')
        self.section_side = tk.StringVar(value='低い側')
        self.place_xyz = tk.StringVar(value='0 64 0')
        self.use_player_position = tk.BooleanVar(value=True)
        self.fast_revision_mode = tk.BooleanVar(value=True)
        self.edit_scope_radius = tk.StringVar(value='2')
        provider_saved, model_saved = read_local_choice(self.manager.root)
        self.llm_provider = tk.StringVar(value=provider_saved)
        self.model = tk.StringVar(value=model_saved)
        self._model_catalog = {}
        self._model_catalog_provider = None
        self.model_details = tk.StringVar(value=describe_model(provider_saved, model_saved, {}))
        self.branch = tk.StringVar(value=self.manager.state.get('tracked_branch', DEFAULT_BRANCH))
        self._make_ui()
        from app.studio_ui_refresh import apply_studio_ui_refresh
        apply_studio_ui_refresh(self)
        # The window manager must not silently discard an expensive, unsaved
        # local-model draft. Plain approved-project exits stay one click.
        self.protocol('WM_DELETE_WINDOW', self.request_close)
        self.place_xyz.trace_add('write', self._on_anchor_changed)
        self._poll_after = self.after(120, self._poll)
        self._startup_after = self.after(2000, self._startup)
        self.after(750, self._start_education_server)
        # Reviewed engine updates are not automatically installable. Do not
        # interrupt users with periodic remote checks; manual check stays available.
        self._check_after = None
        self._v11_seen_sha = ''
        self._v11_ready = None
        self._v11_remote_last_check = 0.0
        self._v11_remote_running = False
        self._v11_watch_after = self.after(8000, self._check_v11_ready_source)

    def request_close(self):
        """Close only after warning about work that exists solely in memory.

        This is the window-manager X path, not a new persistence mechanism:
        never turn an unapproved draft into a committed SOURCE snapshot.
        """
        if self._closed:
            return
        # Non-AI workers may be committing/restoring SOURCE history. Do not
        # interrupt a write in progress or pretend it was cancelled.
        if self.busy and self._active_cancel_event is None:
            messagebox.showinfo('処理中',
                                'SOURCEの確認・保存などを処理中です。完了後に終了してください。',
                                parent=self)
            return
        has_draft = self.pending_revision is not None
        has_unsaved_draft = bool(has_draft and self.pending_revision.get('savedDraftSourceSha')
                                  != (self.pending_revision.get('scene') or {}).get('sourceSha256'))
        has_failed = self.failed_generation is not None
        has_ai_request = self.busy and self._active_cancel_event is not None
        if has_draft or has_failed or has_ai_request:
            notes = []
            if has_draft:
                notes.append('未承認の建築案の画面は閉じます。'
                             + ('未保存の案は終了すると失われます。' if has_unsaved_draft
                                else '保存済み案は次回の起動時に再開できます。'))
            if has_failed:
                notes.append('検証不合格のAI案も終了すると失われます。')
            if has_ai_request:
                notes.append('進行中のAI要求はキャンセルされ、回答は採用されません。')
            notes.append('承認済みの建築と保存履歴は変更しません。')
            notes.append('終了しますか？')
            if not messagebox.askyesno('未保存の作業を破棄して終了',
                                       '\n'.join(notes), parent=self):
                return
        self.destroy()

    def destroy(self):
        # Tk.after callbacks must not run after GUI disposal; shutdown an active
        # read-only listener without editing any world state.
        if self._closed:
            return
        self._closed = True
        self._education_cancel.set()
        self._education_session.close()
        # Closing the window discards any in-flight AI candidate and interrupts
        # this Studio request's socket; never leave a hidden long-running POST.
        if self._active_cancel_event is not None:
            self._active_cancel_event.set()
        for attr in ('_poll_after','_startup_after','_check_after','_section_after','_v11_watch_after'):
            handle=getattr(self,attr,None)
            if handle is not None:
                try:self.after_cancel(handle)
                except tk.TclError:pass
        # Free Tk Variable wrappers on the GUI thread rather than allowing
        # Python's GC to finalize them later from a local-AI worker thread.
        variable_refs=[]
        for attr,value in tuple(self.__dict__.items()):
            if isinstance(value,tk.Variable):
                variable_refs.append(value)
                setattr(self,attr,None)
        # Native VTK/ImageTk can remove a Tcl callback while its Tk widget
        # still retains the callback name. Filter only stale command names so
        # Tk teardown cannot fail by deleting them a second time.
        try:
            live_commands=set(self.tk.splitlist(self.tk.call('info','commands')))
            widgets=[self]
            while widgets:
                widget=widgets.pop()
                widgets.extend(widget.winfo_children())
                commands=getattr(widget,'_tclCommands',None)
                if commands is not None:
                    widget._tclCommands=[name for name in commands if name in live_commands]
        except tk.TclError:
            pass
        super().destroy()
        # Keep Tcl Variable trace commands alive until Tk has removed each
        # widget's registered commands; releasing them first double-deletes
        # trace commands on shutdown in the native preview path.
        variable_refs.clear()
        gc.collect()

    def _inherit_preview_state(self, viewer):
        """Copy only the display state, never SOURCE/history/construction data."""
        viewer.set_detail(self.detail_mode.get())
        viewer.show(self.preview.scene)
        viewer.angle, viewer.elevation = self.preview.angle, self.preview.elevation
        viewer.zoom = self.preview.zoom
        viewer.pan_x, viewer.pan_y = self.preview.pan_x, self.preview.pan_y
        if hasattr(viewer, 'set_section'):
            viewer.set_section(getattr(self.preview, 'section_axis', 'y'),
                               getattr(self.preview, 'section_level', self.preview.cut_level),
                               getattr(self.preview, 'section_side', 'low'))
        else:
            viewer.set_cut_level(self.preview.cut_level)
        if isinstance(viewer, NativeVoxelPreview):
            viewer.set_edit_scope(self.edit_scope)
        viewer.draw()

    def open_large_preview(self):
        """Open the SAME renderer as the main viewer (native stays native)."""
        if self._large_preview_window is not None:
            try:
                if self._large_preview_window.winfo_exists():
                    self._large_preview_window.lift()
                    return
            except tk.TclError:
                pass
            self._large_preview_window = self._large_preview = None
        popup = tk.Toplevel(self)
        popup.title('MAB Studio — 3Dプレビュー（表示のみ）')
        popup.geometry('1320x900')
        popup.minsize(700, 500)
        frame = ttk.Frame(popup, padding=10)
        frame.pack(fill='both', expand=True)
        tools = ttk.Frame(frame)
        tools.pack(fill='x', pady=(0, 7))
        native = isinstance(self.preview, NativeVoxelPreview)
        label = ttk.Label(tools, text=('ネイティブ3D（表示のみ）' if native else
                                       '軽量3D（表示のみ）'))
        label.pack(side='left')
        viewer = None
        try:
            viewer = NativeVoxelPreview(frame) if native else VoxelPreview(frame)
            viewer.pack(fill='both', expand=True)
            popup.update_idletasks()  # Full-size native framebuffer on first open.
            self._inherit_preview_state(viewer)
        except (NativeViewerError, OSError, ValueError, RuntimeError, tk.TclError):
            if viewer is not None:
                viewer.destroy()
            if not native:
                popup.destroy()
                raise
            # Out-of-memory/driver failure: explicitly labelled lightweight
            # fallback, never report this as a successful native 3D render.
            label.configure(text='ネイティブ拡大表示に失敗：軽量3Dで表示（SOURCE不変）')
            viewer = VoxelPreview(frame)
            viewer.pack(fill='both', expand=True)
            self._inherit_preview_state(viewer)
        ttk.Button(tools, text='全体表示', command=viewer.reset_view).pack(side='right')
        for name in reversed(tuple(VoxelPreview.VIEWS)):
            ttk.Button(tools, text=name,
                       command=lambda selected=name: viewer.set_view(selected)).pack(
                           side='right', padx=(0, 4))
        self._large_preview_window = popup
        self._large_preview = viewer
        self._large_preview_target_mode = native
        def close():
            self._large_preview = None
            self._large_preview_window = None
            self._large_preview_target_mode = None
            popup.destroy()
        popup.protocol('WM_DELETE_WINDOW', close)

    def _sync_large_preview(self):
        viewer = self._large_preview
        if viewer is None:
            return
        try:
            if not viewer.winfo_exists():
                self._large_preview = self._large_preview_window = None
                return
            if self._large_preview_target_mode != isinstance(self.preview, NativeVoxelPreview):
                # Switching native/lightweight must also switch the popup.
                self._large_preview_window.destroy()
                self._large_preview = self._large_preview_window = None
                self.open_large_preview()
                return
            if (viewer.scene is self.preview.scene
                    and getattr(viewer, 'section_axis', 'y') == getattr(self.preview, 'section_axis', 'y')
                    and getattr(viewer, 'section_level', viewer.cut_level) ==
                        getattr(self.preview, 'section_level', self.preview.cut_level)
                    and getattr(viewer, 'section_side', 'low') ==
                        getattr(self.preview, 'section_side', 'low')):
                return  # Preserve independent popup orbit/zoom during UI updates.
            self._inherit_preview_state(viewer)
        except tk.TclError:
            self._large_preview = self._large_preview_window = None

    def open_gpu_preview(self):
        """Toggle *embedded* native 3D / lightweight Tk; never open a browser.

        Only SOURCE-verified scene primitives are used. The old widget is
        disposed after the new one is initialized, preserving safe fallback.
        """
        if self.busy or not self.preview.scene:
            messagebox.showinfo('高精細3D', '表示する設計がありません。先に設計を開いてください。')
            return
        old = self.preview
        native = isinstance(old, NativeVoxelPreview)
        if not native and not native_dependencies_available():
            messagebox.showinfo('アプリ内3Dの準備',
                                '高精細のネイティブ3DにはVTKが必要です。\n'
                                '同梱の RUN_STUDIO_NATIVE.bat を起動してください。\n'
                                'アプリ内に表示します（ブラウザーは使いません）。')
            return
        new_view = None
        old_hidden = False
        try:
            new_view = VoxelPreview(self.viewer_host) if native else NativeVoxelPreview(self.viewer_host)
            new_view.on_scene_changed = None
            new_view.set_detail(self.detail_mode.get())
            new_view.show(old.scene)
            if isinstance(new_view, NativeVoxelPreview) and hasattr(new_view, 'set_edit_scope'):
                new_view.on_cell_picked = self._on_edit_cell_picked
                new_view.set_edit_scope(self.edit_scope)
            new_view.angle, new_view.elevation = old.angle, old.elevation
            new_view.zoom = old.zoom
            new_view.pan_x, new_view.pan_y = old.pan_x, old.pan_y
            if hasattr(new_view, 'set_section'):
                new_view.set_section(getattr(old, 'section_axis', 'y'),
                                     getattr(old, 'section_level', old.cut_level),
                                     getattr(old, 'section_side', 'low'))
            else:
                new_view.set_cut_level(old.cut_level)
            # Rendering depends on the *visible* widget size. The old renderer
            # must remain alive until the replacement has drawn successfully;
            # a GPU/VTK error here must never leave the Studio preview blank.
            old.pack_forget()
            old_hidden = True
            new_view.pack(fill='both', expand=True)
            self.viewer_host.update_idletasks()
            new_view.draw()
        except (NativeViewerError, OSError, ValueError, RuntimeError, tk.TclError) as exc:
            if new_view is not None:
                try: new_view.destroy()
                except Exception: pass
            if old_hidden and old.winfo_exists():
                old.pack(fill='both', expand=True)
            # Preserve active renderer, camera, preview popup and SOURCE history.
            self.preview = old
            self._preview_updated()
            self.status.set('3D切替に失敗したため、元の表示を維持しました（SOURCE不変）')
            messagebox.showerror('3D表示を切替えられません', str(exc))
            return
        # Commit only AFTER a real, successful first frame.
        new_view.on_scene_changed = self._preview_updated
        self.preview = new_view
        old.destroy()
        self._preview_updated()
        self.status.set('3D表示をアプリ内で切替えました（SOURCE・ワールド未変更）')

    def _preview_updated(self):
        if isinstance(self.preview, NativeVoxelPreview):
            self.preview.on_cell_picked = self._on_edit_cell_picked
            self.preview.set_edit_scope(self.edit_scope)
        self._sync_large_preview()
        if hasattr(self, 'gpu_view_btn'):
            self.gpu_view_btn.configure(state='normal' if self.preview.scene and not self.busy else 'disabled',
                                        text='軽量3Dに切替' if isinstance(self.preview, NativeVoxelPreview) else '高精細3D（アプリ内）')

    def toggle_edit_scope_pick(self):
        if self.busy or self._revision_scope_locked() or not self.preview.scene:
            return
        if not isinstance(self.preview, NativeVoxelPreview):
            if not native_dependencies_available():
                messagebox.showinfo('3D選択の準備',
                    '修正対象の選択にはネイティブ3Dが必要です。'
                    ' RUN_STUDIO_NATIVE.bat で起動してください。', parent=self)
                return
            self.open_gpu_preview()
        if not isinstance(self.preview, NativeVoxelPreview):
            return
        enabled = not self.preview.edit_pick_mode
        if self.view_mode.get() == '変更差分' or self.view_mode.get() == '地形＋作品':
            self.view_mode.set('修正案（未承認）' if self.pending_revision else '作品のみ')
            self._refresh_view(preserve_camera=True)
        self.preview.set_edit_pick_mode(enabled)
        self.edit_scope_btn.configure(text='3Dで対象をクリック…' if enabled else '3Dで修正範囲を選ぶ')
        self.status.set('修正したいセルをクリックしてください。ドラッグは視点操作です。' if enabled else
                        '修正対象の選択を終了しました。')

    def _on_edit_cell_picked(self, cell):
        if self.busy or self._revision_scope_locked():
            return
        radius = self._read_edit_scope_radius()
        center = [int(value) for value in cell]
        self.edit_scope = {'selected': center, 'radius': radius,
                           'min': [value-radius for value in center],
                           'max': [value+radius for value in center]}
        self.edit_scope = normalize_edit_scope(self.edit_scope)
        if self.pending_revision is not None:
            if self.pending_revision.get('editScope') != self.edit_scope:
                self.pending_revision.pop('savedDraftSourceSha', None)
            self.pending_revision['editScope'] = copy.deepcopy(self.edit_scope)
            self._refresh_buttons()
        if isinstance(self.preview, NativeVoxelPreview):
            self.preview.set_edit_pick_mode(False)
            self.preview.set_edit_scope(self.edit_scope)
        self.edit_scope_btn.configure(text='3Dで修正範囲を選ぶ')
        self._update_edit_scope_label()
        low, high = self.edit_scope['min'], self.edit_scope['max']
        self.status.set(f'選択セル {tuple(center)} 周囲{radius}ブロックを修正対象に設定。'
                        f'範囲 X{low[0]}–{high[0]} Y{low[1]}–{high[1]} Z{low[2]}–{high[2]}。'
                        'この箱の外のSOURCEセル変更は自動でHOLDします。')

    def _read_edit_scope_radius(self):
        try:
            value = int(self.edit_scope_radius.get())
        except (ValueError, tk.TclError):
            value = 2
        value = max(0, min(8, value))
        self.edit_scope_radius.set(str(value))
        return value

    def _update_edit_scope_radius(self):
        if self.busy or self._revision_scope_locked():
            scope = self.edit_scope
            self.edit_scope_radius.set(str(scope['radius']) if scope else '2')
            return
        radius = self._read_edit_scope_radius()
        if self.edit_scope is not None:
            center = self.edit_scope['selected']
            self.edit_scope = normalize_edit_scope({
                'selected': center, 'radius': radius,
                'min': [v-radius for v in center], 'max': [v+radius for v in center]})
            if self.pending_revision is not None:
                if self.pending_revision.get('editScope') != self.edit_scope:
                    self.pending_revision.pop('savedDraftSourceSha', None)
                self.pending_revision['editScope'] = copy.deepcopy(self.edit_scope)
                self._refresh_buttons()
            if isinstance(self.preview, NativeVoxelPreview):
                self.preview.set_edit_scope(self.edit_scope)
            self._update_edit_scope_label()

    def _revision_scope_locked(self):
        return (self.pending_revision or {}).get('kind') == 'revision'

    def _update_edit_scope_label(self):
        if self.edit_scope is None:
            self.edit_scope_label.configure(text='対象未選択')
            self.clear_edit_scope_btn.configure(state='disabled')
        else:
            x, y, z = self.edit_scope['selected']
            self.edit_scope_label.configure(text=f'セル {x}, {y}, {z} ±{self.edit_scope["radius"]}')
            self.clear_edit_scope_btn.configure(state='disabled' if self.busy or self._revision_scope_locked() else 'normal')
        self._refresh_detail_edit_button()

    def clear_edit_scope(self):
        if self.busy or self._revision_scope_locked():
            return
        self.edit_scope = None
        if self.pending_revision is not None:
            if self.pending_revision.get('editScope') is not None:
                self.pending_revision.pop('savedDraftSourceSha', None)
            self.pending_revision['editScope'] = None
            self._refresh_buttons()
        if isinstance(self.preview, NativeVoxelPreview):
            self.preview.set_edit_pick_mode(False)
            self.preview.set_edit_scope(None)
        self.edit_scope_btn.configure(text='3Dで修正範囲を選ぶ')
        self._update_edit_scope_label()

    def _make_ui(self):
        """Creation-first desktop layout. Technical controls live in a separate window."""
        c = {'bg': '#f3f6fb', 'panel': '#ffffff', 'ink': '#13253d',
             'muted': '#617389', 'line': '#dce5ee', 'accent': '#2563eb',
             'pale': '#eaf2ff', 'caution': '#9a5b22'}
        self.configure(bg=c['bg'])
        self.geometry('1270x830')
        self.minsize(990, 690)
        style = ttk.Style(self)
        if 'clam' in style.theme_names():
            style.theme_use('clam')
        style.configure('App.TFrame', background=c['bg'])
        style.configure('Panel.TFrame', background=c['panel'])
        style.configure('TFrame', background=c['panel'])
        style.configure('TLabel', background=c['panel'], foreground=c['ink'],
                        font=('Yu Gothic UI', 10))
        style.configure('Muted.TLabel', background=c['panel'], foreground=c['muted'],
                        font=('Yu Gothic UI', 9))
        style.configure('PageTitle.TLabel', background=c['bg'], foreground=c['ink'],
                        font=('Yu Gothic UI', 20, 'bold'))
        style.configure('Section.TLabel', background=c['panel'], foreground=c['ink'],
                        font=('Yu Gothic UI', 12, 'bold'))
        style.configure('TButton', font=('Yu Gothic UI', 10), padding=(10, 8),
                        background=c['pale'], foreground=c['ink'], borderwidth=0)
        style.map('TButton', background=[('active', '#d9e7fc'), ('disabled', '#e9edf2')])
        style.configure('Primary.TButton', font=('Yu Gothic UI', 11, 'bold'),
                        padding=(13, 12), background=c['accent'], foreground='#fff')
        style.map('Primary.TButton', background=[('active', '#1d4ed8'),
                                                 ('disabled', '#dce4ee')],
                  foreground=[('disabled', '#8796a9')])
        style.configure('Quiet.TButton', font=('Yu Gothic UI', 9), padding=(7, 5),
                        background=c['panel'], foreground='#395573')
        style.configure('TCombobox', padding=6)
        style.configure('TEntry', padding=5)
        style.configure('TCheckbutton', background=c['panel'], foreground=c['ink'])
        style.configure('TSeparator', background=c['line'])

        root = ttk.Frame(self, style='App.TFrame', padding=(20, 13, 20, 13))
        root.pack(fill='both', expand=True)
        header = ttk.Frame(root, style='App.TFrame')
        header.pack(fill='x', pady=(0, 15))
        # The header labels use the root background, not the card surface.
        title = ttk.Frame(header, style='App.TFrame')
        title.pack(side='left', fill='x', expand=True)
        ttk.Label(title, text='MAB Studio', style='PageTitle.TLabel').pack(anchor='w')
        tk.Label(title, text='ローカルAI設計 · SOURCEを確認してから保存',
                 font=('Yu Gothic UI', 9), fg=c['muted'], bg=c['bg']).pack(anchor='w')
        ttk.Button(header, text='保存した作品', command=self.browse_saved_designs,
                   style='Quiet.TButton').pack(side='right', padx=(7, 0))
        ttk.Button(header, text='詳細設定・接続診断', command=self._open_advanced,
                   style='Quiet.TButton').pack(side='right')
        # Resizable workspace: the preview owns most of the width while the
        # assistant remains a compact, user-adjustable right dock.
        body = tk.PanedWindow(root, orient='horizontal', bg='#e2e7ed',
                              borderwidth=0, sashwidth=7, sashrelief='flat',
                              showhandle=False, opaqueresize=True)
        body.pack(fill='both', expand=True)
        right = ttk.Frame(body, style='Panel.TFrame', padding=(12, 10, 10, 9))
        left = ttk.Frame(body, style='Panel.TFrame', padding=(12, 10, 12, 9), width=360)
        left.pack_propagate(False)
        body.add(right, minsize=520, stretch='always')
        body.add(left, minsize=330, stretch='never')
        self._workspace_panes = body
        body.bind('<Configure>', lambda _e: self.after_idle(
            lambda: body.sash_place(0, max(500, min(int(body.winfo_width() * .65),
                                                        body.winfo_width() - 340)), 0))
                  if not getattr(self, '_workspace_sash_initialized', False) else None,
                  add='+')
        body.after(80, lambda: (body.sash_place(
            0, max(500, min(int(body.winfo_width() * .65), body.winfo_width() - 340)), 0),
            setattr(self, '_workspace_sash_initialized', True)))
        left.columnconfigure(0, weight=1)

        # Reserve only the primary workflow at the bottom. Secondary and
        # model controls use on-demand overlays, not the prompt's height.
        self._creation_actions = ttk.Frame(left, style='Panel.TFrame')
        self._creation_actions.pack(side='bottom', fill='x')
        from app.overlay_layout import ScrollableOverlay
        self._extra_creation = ScrollableOverlay(
            self, '作品の補助操作', lambda: self._extra_creation.place_forget())
        self._model_controls = ScrollableOverlay(
            self, 'AIモデル', self._toggle_model_controls)
        ttk.Label(self._model_controls.content, text='使用するモデルを選択',
                  style='Muted.TLabel').pack(anchor='w', pady=(2, 6))
        self.provider_box = ttk.Combobox(self._model_controls.content, textvariable=self.llm_provider,
                              values=('Ollama', 'LM Studio'), state='readonly')
        self.provider_box.pack(fill='x')
        self.provider_box.bind('<<ComboboxSelected>>', lambda _: self._provider_changed())
        mrow = ttk.Frame(self._model_controls.content, style='Panel.TFrame')
        mrow.pack(fill='x', pady=(6, 5))
        mrow.columnconfigure(0, weight=1)
        self.model_box = ttk.Combobox(mrow, textvariable=self.model)
        self.model_box.grid(row=0, column=0, sticky='ew', padx=(0, 5))
        self.model_box.bind('<<ComboboxSelected>>', lambda _: self._remember_model_choice())
        self.models_btn = ttk.Button(mrow, text='更新', command=self.refresh_models,
                                     style='Quiet.TButton')
        self.models_btn.grid(row=0, column=1)
        ttk.Label(self._model_controls.content, textvariable=self.model_details,
                  style='Muted.TLabel', wraplength=320).pack(anchor='w', pady=(0, 5))
        self.model.trace_add('write', self._update_model_details)
        self.model_advisor_btn = ttk.Button(self._model_controls.content, text='PC性能・モデル比較',
            command=self.show_model_advisor, style='Quiet.TButton')
        self.model_advisor_btn.pack(anchor='w', pady=(0, 4))
        self.unload_btn = ttk.Button(self._model_controls.content, text='選択モデルをアンロード',
                                     command=self.unload_selected_model,
                                     style='Quiet.TButton')
        self.unload_btn.pack(anchor='w', pady=(0, 6))
        self._model_expanded = False
        self._model_toggle = ttk.Button(left, text='AIモデル・接続  ▾',
                                        command=self._toggle_model_controls,
                                        style='Quiet.TButton')
        self._model_toggle.pack(fill='x', pady=(0, 7))
        self._model_summary = ttk.Label(left, textvariable=self.model, style='Muted.TLabel')
        self._model_summary.pack(anchor='w', pady=(0, 7))

        ttk.Label(left, text='作品アシスタント', style='Section.TLabel').pack(anchor='w')
        self.prompt_context_label = ttk.Label(
            left, text='日本語で建築・地形・宇宙船・生物など、自由に指示できます。',
            style='Muted.TLabel', wraplength=320)
        self.prompt_context_label.pack(anchor='w', pady=(2, 6))
        self.prompt_mode = tk.StringVar(value='new')
        mode_row = ttk.Frame(left, style='Panel.TFrame')
        mode_row.pack(fill='x', pady=(0, 5))
        ttk.Radiobutton(mode_row, text='新しい作品', value='new',
                        variable=self.prompt_mode).pack(side='left')
        ttk.Radiobutton(mode_row, text='表示中を修正', value='revise',
                        variable=self.prompt_mode).pack(side='left', padx=(10, 0))
        self.prompt = tk.Text(left, height=5, wrap='word', font=('Yu Gothic UI', 10),
                              relief='flat', borderwidth=0, bg='#f5f8fd', fg=c['ink'],
                              padx=12, pady=12, insertbackground=c['ink'],
                              highlightbackground=c['line'], highlightcolor=c['accent'],
                              highlightthickness=1, undo=True)
        self.prompt.pack(fill='both', expand=True, pady=(0, 6))
        self.generic_prepare_btn = ttk.Button(self._creation_actions,
            text='新しい作品を準備（XYZ指定）', command=self.prepare_generic_design,
            style='Primary.TButton')
        self.generic_prepare_btn.pack(fill='x', pady=(0, 3))
        self.generic_execute_btn = ttk.Button(self._creation_actions,
            text='準備済み要求を承認して1回実行',
            command=self.execute_approved_generic, state='disabled',
            style='Primary.TButton')
        self.generic_execute_btn.pack(fill='x', pady=(0, 3))
        self.generate_btn = ttk.Button(self._extra_creation.content, text='建築専用の新規設計（従来版）',
                                       command=lambda: self._run_extra_creation(self.generate))
        self.generate_btn.pack(fill='x', pady=(0, 3))
        self.generic_terrain_enabled = tk.BooleanVar(value=False)
        self.generic_terrain_box = ttk.Checkbutton(self._extra_creation.content,
            text='読取済み地形を汎用AIに渡す（任意）',
            variable=self.generic_terrain_enabled)
        self.generic_terrain_box.pack(anchor='w', pady=(0, 3))
        self.generic_accept_btn = ttk.Button(self._creation_actions,
            text='準備した汎用結果を読み込む', command=self.accept_prepared_generic,
            state='disabled')
        self.generic_accept_btn.pack(fill='x', pady=(0, 3))
        self._creation_note = ttk.Label(self._extra_creation.content,
                  text='要求準備だけではモデルへ送信しません。準備済み要求を専用ボタンで承認すると1回実行し、結果は未承認案として確認します。',
                  style='Muted.TLabel', wraplength=320)
        self._creation_note.pack(anchor='w', pady=(0, 5))
        self.repair_generation_btn = ttk.Button(
            self._extra_creation.content, text='検証不合格のAI案を修正（1回）',
            command=lambda: self._run_extra_creation(self.repair_failed_generation))
        # Only visible when one real generated proposal failed SOURCE validation.
        self.revise_btn = ttk.Button(self._creation_actions, text='この指示で今の建築を修正',
                                     command=self.revise_design, state='disabled')
        self.revise_btn.pack(fill='x', pady=(0, 3))
        self.extra_creation_btn = ttk.Button(self._creation_actions,
            text='SOURCE・保存案・その他の操作', command=self._open_extra_creation,
            style='Quiet.TButton')
        self.extra_creation_btn.pack(fill='x')
        self.sample_btn = ttk.Button(self._extra_creation.content, text='AIなしでサンプルを見る',
                                     command=lambda: self._run_extra_creation(self.show_sample), style='Quiet.TButton')
        self.sample_btn.pack(anchor='w')
        self.import_v11_btn = ttk.Button(
            self._extra_creation.content, text='SOURCEを開く',
            command=lambda: self._run_extra_creation(self.import_external_v11_source), style='Quiet.TButton')
        self.import_v11_btn.pack(fill='x', pady=(3, 0))
        self.compose_btn = ttk.Button(self._extra_creation.content, text='別のSOURCE作品を合成',
            command=lambda: self._run_extra_creation(self.compose_source), style='Quiet.TButton', state='disabled')
        self.compose_btn.pack(fill='x', pady=(3, 0))
        self.open_draft_btn = ttk.Button(
            self._extra_creation.content, text='保存した未承認案を開く',
            command=lambda: self._run_extra_creation(self.open_saved_unapproved_draft), style='Quiet.TButton')
        self.open_draft_btn.pack(fill='x', pady=(3, 0))
        self.v11_ready_btn = ttk.Button(
            self._extra_creation.content, text='V11の新しい建築案を確認',
            command=lambda: self._run_extra_creation(self.import_latest_v11_source), style='Quiet.TButton')
        # Only appears when a producer has published a compatible SOURCE;
        # it is never accepted as a saved project without a separate click.
        # Keyboard alternative when Windows display scaling limits visible space.
        # ttk.Button.invoke() respects its disabled state, including during AI work.
        self.prompt.bind('<Control-Return>', self._submit_prompt_shortcut)
        self.prompt.bind('<Control-Shift-Return>', self._submit_prompt_shortcut)
        # Construction is already labelled disabled in the status bar;
        # repeating a multi-line warning here used valuable vertical space.

        top = ttk.Frame(right, style='Panel.TFrame')
        top.pack(fill='x', pady=(0, 10))
        self._preview_title = ttk.Label(top, text='3Dプレビュー', style='Section.TLabel')
        self.gpu_view_btn = ttk.Button(top, text='高精細3D（アプリ内）', command=self.open_gpu_preview,
                                       style='Primary.TButton', state='disabled')
        # Keep actions in one frame so they can flow onto a second line on
        # narrower Windows displays, instead of overlapping each other.
        self._preview_actions = ttk.Frame(top, style='Panel.TFrame')
        ttk.Button(self._preview_actions, text='3Dを拡大', command=self.open_large_preview,
                   style='Quiet.TButton').pack(side='right', padx=(7, 0))
        self.export_btn = ttk.Button(self._preview_actions, text='SOURCE JSONを書き出す',
                                     command=self.export_design, style='Quiet.TButton', state='disabled')
        self.export_btn.pack(side='right', padx=(6, 0))
        self.restore_btn = ttk.Button(self._preview_actions, text='前に戻す',
                                      command=self.undo_or_restore, style='Quiet.TButton', state='disabled')
        self.restore_btn.pack(side='right')

        tools = ttk.Frame(right, style='Panel.TFrame')
        tools.pack(fill='x', pady=(0, 9))
        self.view_box = ttk.Combobox(tools, textvariable=self.view_mode, state='readonly',
                                     width=17, values=('作品のみ', '修正案（未承認）', '変更差分', '地形＋作品'))
        self.view_box.pack(side='left', padx=(0, 7))
        self.view_box.bind('<<ComboboxSelected>>', lambda _: self._refresh_view(preserve_camera=True))
        detail_box = ttk.Combobox(tools, textvariable=self.detail_mode, state='readonly',
                                   width=16, values=tuple(VoxelPreview.DETAIL_LIMITS))
        detail_box.pack(side='left')
        ttk.Button(tools, text='全体表示', command=lambda: self.preview.reset_view(),
                   style='Quiet.TButton').pack(side='left', padx=(8, 0))
        detail_box.bind('<<ComboboxSelected>>', lambda _: self.preview.set_detail(self.detail_mode.get()))
        ttk.Label(tools, text='SOURCE検証・3D編集・Education施工', style='Muted.TLabel').pack(side='right')
        # One-click camera directions for reviewing different facades/floors.
        # Pure view state; no new SOURCE computation, history, or world writes.
        camera_bar = ttk.Frame(right, style='Panel.TFrame')
        camera_bar.pack(fill='x', pady=(0, 7))
        ttk.Label(camera_bar, text='視点', style='Muted.TLabel').pack(side='left', padx=(0, 7))
        self._camera_controls = ttk.Frame(camera_bar, style='Panel.TFrame')
        self._camera_controls.pack(side='left')
        self.camera_buttons = {}
        for name in VoxelPreview.VIEWS:
            button = ttk.Button(self._camera_controls, text=name,
                                command=lambda selected=name: self.preview.set_view(selected),
                                style='Quiet.TButton', width=4)
            self.camera_buttons[name] = button
        self._camera_hint = ttk.Label(camera_bar, text='F：全体表示', style='Muted.TLabel')

        editbar = ttk.Frame(right, style='Panel.TFrame')
        editbar.pack(fill='x', pady=(0, 7))
        self.edit_scope_btn = ttk.Button(editbar, text='3Dで修正範囲を選ぶ',
                                         command=self.toggle_edit_scope_pick,
                                         style='Quiet.TButton')
        self.edit_scope_btn.pack(side='left')
        ttk.Label(editbar, text='周囲').pack(side='left', padx=(8, 3))
        self.edit_scope_radius_box = ttk.Spinbox(editbar, from_=0, to=8, width=3,
                                                textvariable=self.edit_scope_radius,
                                                command=self._update_edit_scope_radius)
        self.edit_scope_radius_box.pack(side='left')
        self.edit_scope_radius_box.bind('<Return>', lambda _: self._update_edit_scope_radius())
        self.edit_scope_radius_box.bind('<FocusOut>', lambda _: self._update_edit_scope_radius())
        ttk.Label(editbar, text='ブロック').pack(side='left', padx=(3, 9))
        self.edit_scope_label = ttk.Label(editbar, text='対象未選択', style='Muted.TLabel')
        self.edit_scope_label.pack(side='left', fill='x', expand=True)
        self.clear_edit_scope_btn = ttk.Button(editbar, text='解除',
                                               command=self.clear_edit_scope,
                                               style='Quiet.TButton', state='disabled')
        self.clear_edit_scope_btn.pack(side='right')
        self.detail_edit_btn = ttk.Button(editbar, text='細部編集',
            command=self.show_detail_editor, style='Quiet.TButton', state='disabled')
        self.detail_edit_btn.pack(side='right', padx=(0, 5))

        self.reviewbar = ttk.Frame(right, style='Panel.TFrame')
        self.reviewbar.columnconfigure(0, weight=1)
        self.reviewbar_label = ttk.Label(self.reviewbar, text='未承認の修正案', style='Section.TLabel')
        self.reviewbar_label.grid(row=0, column=0, sticky='w', padx=(0, 12))
        self.approve_draft_btn = ttk.Button(self.reviewbar, text='修正案を承認',
                                            command=self.approve_revision, state='disabled',
                                            style='Primary.TButton')
        self.approve_draft_btn.grid(row=0, column=1, sticky='w', padx=(0, 6))
        self.reject_draft_btn = ttk.Button(self.reviewbar, text='却下',
                                           command=self.reject_revision, state='disabled')
        self.reject_draft_btn.grid(row=0, column=2, sticky='w')
        self.compare_draft_btn = ttk.Button(self.reviewbar, text='元の作品を見る',
                                            command=self.toggle_draft_comparison,
                                            style='Quiet.TButton', state='disabled', width=12)
        self.compare_draft_btn.grid(row=1, column=0, sticky='w', pady=(6, 0))
        self.export_draft_btn = ttk.Button(self.reviewbar, text='未承認の案を保存',
                                          command=self.export_draft_source, style='Quiet.TButton',
                                          state='disabled')
        self.export_draft_btn.grid(row=1, column=1, sticky='w', pady=(6, 0))
        self.generic_note_btn = ttk.Button(self.reviewbar, text='AI説明',
            command=self.show_generic_review_note, style='Quiet.TButton', state='disabled')
        self.generic_note_btn.grid(row=1, column=2, sticky='w', pady=(6, 0))
        self._reviewbar_visible = False
        self.viewer_host = ttk.Frame(right, style='Panel.TFrame')
        self.viewer_host.pack(fill='both', expand=True)
        # The one-click native launcher activates the embedded engine from
        # startup; ordinary Python sources continue to work without VTK.
        prefer_native = (os.environ.get('MAB_STUDIO_NATIVE') == '1' or
                         (getattr(sys, 'frozen', False) and native_dependencies_available()))
        if prefer_native and native_dependencies_available():
            try:
                self.preview = NativeVoxelPreview(self.viewer_host)
            except (NativeViewerError, OSError, RuntimeError):
                self.preview = VoxelPreview(self.viewer_host)
        else:
            self.preview = VoxelPreview(self.viewer_host)
        self._large_preview_window = None
        self._large_preview = None
        self._large_preview_target_mode = None
        self.preview.on_scene_changed = self._preview_updated
        if isinstance(self.preview, NativeVoxelPreview):
            self.preview.on_cell_picked = self._on_edit_cell_picked
        self.preview.pack(fill='both', expand=True)
        sectionbar = ttk.Frame(right, style='Panel.TFrame')
        sectionbar.pack(fill='x', pady=(9, 3))
        self.section_toggle = ttk.Checkbutton(sectionbar, text='断面表示',
                                              variable=self.section_enabled,
                                              command=self._section_changed)
        self.section_toggle.pack(side='left')
        ttk.Label(sectionbar, text='軸').pack(side='left', padx=(9, 3))
        self.section_axis_box = ttk.Combobox(sectionbar, textvariable=self.section_axis,
                                             state='readonly', width=4, values=('X', 'Y', 'Z'))
        self.section_axis_box.pack(side='left')
        self.section_axis_box.bind('<<ComboboxSelected>>', lambda _: self._sync_section_controls())
        ttk.Label(sectionbar, text='残す側').pack(side='left', padx=(8, 3))
        self.section_side_box = ttk.Combobox(sectionbar, textvariable=self.section_side,
                                             state='readonly', width=8,
                                             values=('低い側', '高い側'))
        self.section_side_box.pack(side='left')
        self.section_side_box.bind('<<ComboboxSelected>>', lambda _: self._section_changed())
        self.section_view_btn = ttk.Button(sectionbar, text='断面側を見る',
                                           command=self._view_section_face)
        self.section_view_btn.pack(side='left', padx=(5, 0))
        self.section_scale = tk.Scale(sectionbar, from_=0, to=96, orient='horizontal',
                                      variable=self.section_level, showvalue=True, length=175,
                                      resolution=1, bg=c['panel'], highlightthickness=0,
                                      command=lambda _: self._queue_section_change())
        self.section_scale.pack(side='left', padx=(4, 7))
        self._section_hint = ttk.Label(sectionbar, text='表示のみ・SOURCE不変',
                                       style='Muted.TLabel')
        self.section_scale.configure(state='disabled')
        self.caption = tk.StringVar(value='建築のプレビューがここに表示されます')
        ttk.Separator(left).pack(fill='x', pady=(8, 6))
        ttk.Label(left, text='対象・処理結果', style='Muted.TLabel').pack(anchor='w')
        self._assistant_caption_text = tk.StringVar(value='建築のプレビューがここに表示されます')
        self._assistant_caption = ttk.Label(left, textvariable=self._assistant_caption_text,
                                             style='Muted.TLabel', wraplength=320,
                                             justify='left')
        self._assistant_caption.pack(fill='x', anchor='w', pady=(2, 5))
        self.status = tk.StringVar(value='準備中')
        self._assistant_status_text = tk.StringVar(value='準備中')
        self._assistant_status = ttk.Label(left, textvariable=self._assistant_status_text,
                                            style='Muted.TLabel', wraplength=320,
                                            justify='left')
        self._assistant_status.pack(fill='x', anchor='w')
        statusbar = ttk.Frame(root, style='App.TFrame')
        statusbar.pack(fill='x', pady=(12, 0))
        self.cancel_btn = ttk.Button(statusbar, text='生成をキャンセル',
                                     command=self._cancel_active_ai, state='disabled')
        self.cancel_btn.pack(side='right', padx=(8, 0))
        tk.Label(statusbar, textvariable=self.status, bg=c['bg'], fg='#3d5876',
                 anchor='w', font=('Yu Gothic UI', 9)).pack(side='left', fill='x', expand=True)
        tk.Label(statusbar, text='● 施工機能は無効', bg=c['bg'], fg=c['caution'],
                 font=('Yu Gothic UI', 9)).pack(side='right')

        # Advanced controls are constructed once, but never occupy normal view.
        # Keeping the same widget identities preserves tests and all workflows.
        # An on-demand overlay avoids adding a hidden top-level window to normal
        # operation, which otherwise also intercepts history dialogs on Windows.
        self._compact_layout = None
        right.bind('<Configure>', self._on_preview_width)
        self._set_compact_layout(False)
        self._advanced = ttk.Frame(self, style='Panel.TFrame', padding=6)
        advanced = ttk.Frame(self._advanced, style='Panel.TFrame', padding=20)
        advanced.pack(fill='both', expand=True)
        ttk.Label(advanced, text='エンジン管理・地形・Education',
                  style='Section.TLabel').pack(anchor='w')
        ttk.Label(advanced, text='普段の建築には不要です。SOURCE検証とワールド保護条件は変更しません。',
                  style='Muted.TLabel').pack(anchor='w', pady=(3, 14))
        self.engine_state = tk.StringVar(value='エンジンを確認中')
        ttk.Label(advanced, text='MABエンジン', style='Section.TLabel').pack(anchor='w')
        ttk.Label(advanced, textvariable=self.engine_state, style='Muted.TLabel').pack(anchor='w', pady=3)
        ttk.Separator(advanced).pack(fill='x', pady=(5, 8))
        ttk.Label(advanced, text='V11生成版（隔離候補）', style='Section.TLabel').pack(anchor='w')
        self.v11_version_state = tk.StringVar(value='未確認 / Studio生成経路へ未接続')
        ttk.Label(advanced, textvariable=self.v11_version_state, style='Muted.TLabel',
                  wraplength=720, justify='left').pack(anchor='w', pady=(2, 5))
        v11_update_row = ttk.Frame(advanced, style='Panel.TFrame')
        v11_update_row.pack(fill='x', pady=(0, 8))
        self.v11_check_btn = ttk.Button(v11_update_row, text='V11最新版を確認',
                                        command=self.check_v11_update)
        self.v11_check_btn.pack(side='left', padx=(0, 6))
        self.v11_install_btn = ttk.Button(v11_update_row, text='最新候補を隔離取得',
                                          command=self.install_v11_candidate, state='disabled')
        self.v11_install_btn.pack(side='left', padx=(0, 6))
        self.v11_rollback_btn = ttk.Button(v11_update_row, text='前の候補へ戻す',
                                           command=self.rollback_v11_candidate, state='disabled')
        self.v11_rollback_btn.pack(side='left')
        v11_review_row = ttk.Frame(advanced, style='Panel.TFrame')
        v11_review_row.pack(fill='x', pady=(0, 5))
        ttk.Button(v11_review_row, text='保存済みV11 runをレビュー表示',
                   command=self.open_v11_review).pack(side='left')
        ttk.Label(v11_review_row, text='検証済みV11コンパイラで再照合。正式B143合格・承認・保存・施工とは分離。',
                  style='Muted.TLabel', wraplength=520).pack(side='left', padx=(8, 0))
        ttk.Label(advanced, text='候補コードは実行しません。通常V11実行監視の接続が確立するまで生成未接続です。',
                  style='Muted.TLabel', wraplength=720).pack(anchor='w', pady=(0, 6))
        self.install_btn = ttk.Button(advanced, text='確認済みB143を導入', command=self.install_baseline)
        self.install_btn.pack(fill='x', pady=(5, 6))
        branchrow = ttk.Frame(advanced)
        branchrow.pack(fill='x', pady=(0, 7))
        branchrow.columnconfigure(0, weight=1)
        ttk.Entry(branchrow, textvariable=self.branch).grid(row=0, column=0, sticky='ew', padx=(0, 6))
        ttk.Button(branchrow, text='追跡先を保存', command=self.save_branch).grid(row=0, column=1)
        updates = ttk.Frame(advanced)
        updates.pack(fill='x', pady=(0, 10))
        self.check_btn = ttk.Button(updates, text='GitHub更新を確認', command=self.check_update)
        self.check_btn.pack(side='left', padx=(0, 6))
        self.apply_btn = ttk.Button(updates, text='検証して更新', command=self.install_pending, state='disabled')
        self.apply_btn.pack(side='left', padx=(0, 6))
        self.rollback_btn = ttk.Button(updates, text='以前のエンジンへ戻す', command=self.rollback)
        self.rollback_btn.pack(side='left')
        ttk.Separator(advanced).pack(fill='x', pady=(7, 14))
        ttk.Label(advanced, text='接続・設計履歴', style='Section.TLabel').pack(anchor='w')
        quick = ttk.Frame(advanced)
        quick.pack(fill='x', pady=(6, 13))
        ttk.Button(quick, text='接続診断', command=self.diagnose).pack(side='left', padx=(0, 6))
        self.load_btn = ttk.Button(quick, text='最後の設計を開く', command=self.load_saved_design)
        self.load_btn.pack(side='left', padx=(0, 6))
        self.browse_btn = ttk.Button(quick, text='保存済み一覧', command=self.browse_saved_designs)
        self.browse_btn.pack(side='left')
        ttk.Checkbutton(advanced, text='AI修正を軽量化（変更要素だけ生成）',
                        variable=self.fast_revision_mode).pack(anchor='w', pady=(0, 8))
        ttk.Separator(advanced).pack(fill='x', pady=(1, 14))
        ttk.Label(advanced, text='地形・Minecraft Education', style='Section.TLabel').pack(anchor='w')
        self.edu_btn = ttk.Button(advanced, text='Minecraft Educationに建てる',
                                  command=self.start_education_build,
                                  style='Primary.TButton', state='disabled')
        self.edu_btn.pack(fill='x', pady=(8, 4))
        ttk.Checkbutton(advanced, text='プレイヤーの近くに建築',
                        variable=self.use_player_position).pack(anchor='w', pady=(0, 6))
        terrainbar = ttk.Frame(advanced)
        terrainbar.pack(fill='x', pady=(9, 6))
        ttk.Label(terrainbar, text='予定位置 XYZ').pack(side='left')
        self.anchor_entry = ttk.Entry(terrainbar, textvariable=self.place_xyz, width=18)
        self.anchor_entry.pack(side='left', padx=(8, 10))
        self.anchor_entry.bind('<FocusOut>', lambda _: self._refresh_view() if self.view_mode.get()=='地形＋作品' else None)
        self.anchor_entry.bind('<Return>', lambda _: self._refresh_view() if self.view_mode.get()=='地形＋作品' else None)
        self.import_terrain_btn = ttk.Button(terrainbar, text='.mcworldを読み取る', command=self.import_terrain)
        self.import_terrain_btn.pack(side='left')
        ttk.Button(terrainbar, text='B134結果を読み込む',
                   command=self.import_education_diagnostic).pack(side='left', padx=(8, 0))
        educationbar = ttk.Frame(advanced)
        educationbar.pack(fill='x', pady=(0, 8))
        self.edu_live_btn = ttk.Button(educationbar, text='Educationから階段を読取',
                                       command=self.start_education_readonly)
        self.edu_live_btn.pack(side='left', padx=(0, 6))
        self.edu_stop_btn = ttk.Button(educationbar, text='読取待機を停止',
                                       command=self.stop_education_readonly, state='disabled')
        self.edu_stop_btn.pack(side='left')
        ttk.Label(advanced, text='予定位置XYZを原点にします。施工は採用済みARTのみ有効です。',
                  style='Muted.TLabel').pack(anchor='w')
        ttk.Button(advanced, text='閉じる', command=self._advanced.place_forget).pack(side='right', pady=(10, 0))

    def _submit_prompt_shortcut(self, _event):
        # Dispatch only to the action selected in the visible mode control.
        if self.prompt_mode.get() == 'revise':
            self.revise_btn.invoke()
        else:
            self.generic_prepare_btn.invoke()
        return 'break'

    def _run_extra_creation(self, action):
        self._extra_creation.place_forget()
        return action()

    def _open_extra_creation(self):
        if self._model_expanded:
            self._toggle_model_controls()
        self._advanced.place_forget()
        self._extra_creation.show()

    def _toggle_model_controls(self):
        if self._model_expanded:
            self._model_controls.place_forget()
            self._model_toggle.configure(text='AIモデル・接続  ▾')
        else:
            self._extra_creation.place_forget()
            self._advanced.place_forget()
            self._model_controls.show()
            self._model_toggle.configure(text='AIモデル・接続  ▴')
        self._model_expanded = not self._model_expanded

    def _on_preview_width(self, event):
        # This is a view-only layout switch. Never recompute or mutate SOURCE.
        if event.widget is not None:
            self._set_compact_layout(event.width < 700)

    def _set_compact_layout(self, compact: bool):
        if self._compact_layout is compact:
            return
        self._compact_layout = compact
        self._preview_title.pack_forget()
        self.gpu_view_btn.pack_forget()
        self._preview_actions.pack_forget()
        if compact:
            self._preview_actions.pack(side='bottom', fill='x')
        self._preview_title.pack(side='left')
        self.gpu_view_btn.pack(side='right', padx=(7, 0))
        if not compact:
            self._preview_actions.pack(side='right')
        for i, button in enumerate(self.camera_buttons.values()):
            button.grid(row=i // 3 if compact else 0, column=i % 3 if compact else i,
                        sticky='w', padx=(0, 3), pady=(0, 2))
        if compact:
            self._camera_hint.pack_forget()
            self._section_hint.pack_forget()
        else:
            self._camera_hint.pack(side='right')
            self._section_hint.pack(side='left')

    def _open_advanced(self):
        self._extra_creation.place_forget()
        if self._model_expanded:
            self._toggle_model_controls()
        self._advanced.place(relx=0.5, rely=0.5, anchor='center',
                             relwidth=0.72, relheight=0.92)
        self._advanced.lift()
        self._advanced.focus_set()

    def _startup(self):
        from app.startup_engine import startup_engine
        self._update_engine_label()
        if self.busy or self.pending_revision is not None:
            return
        def ready(result):
            self._update_engine_label()
            if result == 'RECOVERY_HELD':
                self.caption.set('正常版に復帰できませんでした。作品・履歴は保持しています。')
                self.refresh_models()
                return
            messages = {
                'INSTALLED': '安全確認済みB143の初期導入完了。',
                'UPDATED': '審査済みエンジンへ更新しました。',
                'ROLLED_BACK': '以前の正常版へ復帰しました。',
                'KEPT_CURRENT': '更新を保留し、現在の正常版を維持しました。',
            }
            if result in messages:
                self.caption.set(messages[result])
            self._restore_last_session()
        self._start('起動時：審査済みエンジンと保存作品を確認中',
                    lambda: startup_engine(self.manager, self.history), ready, quiet=True)

    def _restore_last_session(self):
        """Reopen the last approved design without changing history or world.

        A corrupt or incompatible last snapshot is held, never silently
        reconstructed or overwritten. The local model list is still available.
        """
        engine = self.manager.active_path
        if engine is None:
            return
        def work():
            try:
                saved = self.history.head()
                if saved is None:
                    return None, None, None
                compiled = run_bridge(engine, saved['design'])
                if (compiled['sourceSha256'] != saved['sourceSha256'] or
                        compiled['geometrySha256'] != saved['geometrySha256']):
                    raise StudioError('保存時と現在のSOURCEが一致しません')
                return saved, compiled, None
            except (StudioError, OSError, ValueError, KeyError, TypeError) as exc:
                return None, None, str(exc)[:220]
        def done(result):
            saved, compiled, problem = result
            if problem:
                self.caption.set('前回の設計は安全に開けませんでした。履歴を変更していません: '+problem)
            elif saved is not None:
                self.edit_scope = None
                self._update_edit_scope_label()
                self.failed_generation = None
                self.current_snapshot = saved
                self.design = saved['design']
                self.scene = compiled
                self.delta = None
                self.pending_revision = None
                self._sync_preview_outputs(self.design, self.scene)
                self.view_mode.set('作品のみ')
                self._refresh_view()
                self._refresh_buttons()
                self.export_btn.configure(state='normal')
                self.caption.set('前回の建築「'+self.design['title']+'」をSOURCE再検証して復元（ワールド未変更）')
            # The draft offer depends on a readable approved-history HEAD.
            # A failed restore already explains the problem; do not open a
            # second modal or miscount a corrupt history as a corrupt draft.
            if problem is None:
                self._offer_saved_unapproved_draft()
            self.refresh_models()
        self._start('前回のSOURCE建築を安全に再開中（推論・施工なし）', work, done, quiet=True)

    def _offer_saved_unapproved_draft(self):
        """Offer saved proposals after approved-session restore has completed."""
        if self._startup_draft_offer_shown:
            return
        self._startup_draft_offer_shown = True
        folder = self.manager.root / 'unapproved-drafts'
        held = 0
        try:
            current = self.history.head()
            head_id = current['revisionId'] if current else None
            head_sha = current.get('snapshotSha256') if current else None
            candidates = []
            for path in folder.glob('*.json'):
                if not path.is_file() or path.is_symlink():
                    continue
                try:
                    _, metadata = read_unapproved_draft(path)
                except (StudioError, OSError, ValueError, TypeError):
                    held += 1
                    continue
                if (metadata.get('engineSha') != self.manager.active_sha
                        or metadata.get('expectedHead') != head_id
                        or metadata.get('expectedHeadSnapshotSha256') != head_sha):
                    # Superseded drafts remain on disk, but are not offered as
                    # current review work after an approval/history change.
                    continue
                candidates.append(path)
        except (StudioError, OSError, ValueError, TypeError):
            candidates = []
            held += 1
        if not candidates:
            if held:
                messagebox.showwarning('保存案を復元できません',
                    f'未承認案ファイル{held}件を破損・不整合のためHOLDしました。\n'
                    'ファイルと承認済み履歴は変更していません。', parent=self)
            return
        if messagebox.askyesno(
                '保存した未承認案',
                f'保存済みの未承認案が{len(candidates)}件あります。\n'
                '承認済み履歴は変更せず、選んだ案を固定B143で確認してレビューを再開しますか？',
                parent=self):
            self.open_saved_unapproved_draft()

    def open_saved_unapproved_draft(self):
        if self.busy or self.pending_revision is not None:
            return
        engine = self.manager.active_path
        if engine is None:
            messagebox.showwarning('固定B143未導入', '確認済みB143を導入してから開いてください。')
            return
        folder = self.manager.root / 'unapproved-drafts'
        folder.mkdir(parents=True, exist_ok=True)
        filename = filedialog.askopenfilename(
            title='保存した未承認案を開く（再検証後も未承認）',
            initialdir=str(folder), filetypes=[('MAB Studio 未承認案', '*.json')])
        if filename:
            return self._open_saved_unapproved_filename(filename)

    def show_generic_review_note(self):
        candidate = self.pending_revision
        if self.busy or not candidate or 'genericReview' not in candidate:
            return
        try:
            scene = candidate['scene']
            note = validate_generic_review_note(candidate['genericReview'],
                scene['sourceSha256'], scene['geometrySha256'])
        except (KeyError, ValueError):
            messagebox.showwarning('AI説明', '表示中のSOURCEと説明が一致しません。', parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title('AIの設計説明・前提と制約')
        dialog.transient(self)
        dialog.geometry('560x420')
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Button(panel, text='閉じる', command=dialog.destroy).pack(side='bottom', pady=(8, 0))
        content = scrolledtext.ScrolledText(panel, wrap='word', font=('Yu Gothic UI', 10))
        content.pack(fill='both', expand=True)
        content.insert('end', 'AI自身の説明です。要望の達成や実際の施工を保証するものではありません。\n\n'
            + '【設計説明】\n' + note['explanation'] + '\n\n【前提・制約】\n'
            + ('\n'.join('・' + item for item in note['assumptions']) if note['assumptions']
               else 'AIからの記載なし（制約がないことの証明ではありません）')
            + '\n\n【SOURCE照合】\n' + note['sourceSha256'])
        content.configure(state='disabled')

    def _open_saved_unapproved_filename(self, filename):
        if self.busy or self.pending_revision is not None:
            return False
        engine = self.manager.active_path
        if engine is None:
            return False
        engine_sha = self.manager.active_sha
        def work():
            design, metadata = read_unapproved_draft(filename)
            if engine_sha not in PROJECT_ENGINE_SHAS or metadata['engineSha'] != engine_sha:
                raise StudioError('保存時と現在の固定B143 SHAが異なります。復元をHOLDしました')
            head = self.history.head()
            head_id = head['revisionId'] if head else None
            head_sha = head.get('snapshotSha256') if head else None
            if (metadata.get('expectedHead') != head_id
                    or metadata.get('expectedHeadSnapshotSha256') != head_sha):
                raise StudioError('保存時から承認済み履歴HEADが変わりました。復元をHOLDしました')
            scene = run_bridge(engine, design)
            if (scene['sourceSha256'] != metadata['sourceSha256']
                    or scene['geometrySha256'] != metadata['geometrySha256']):
                raise StudioError('SOURCEまたはgeometryのSHAが保存時と異なります。復元をHOLDしました')
            if metadata['draftKind'] == 'revision':
                if (head is None or metadata.get('parentId') != head_id
                        or metadata.get('parentGeometrySha256') != head['geometrySha256']):
                    raise StudioError('修正案の承認済み基準建築が一致しません。復元をHOLDしました')
                before = run_bridge(engine, head['design'])
                if (before['sourceSha256'] != head['sourceSha256'] or
                        before['geometrySha256'] != head['geometrySha256']):
                    raise StudioError('修正元を再現できません。復元をHOLDしました')
                assert_changes_within_scope(before, scene, metadata.get('editScope'))
            previous = restore_previous_draft(metadata, lambda d: run_bridge(engine, d))
            return design, metadata, scene, head, previous
        def done(result):
            design, metadata, scene, head, previous = result
            current = self.history.head()
            if (self.manager.active_path != engine or self.manager.active_sha != engine_sha
                    or self.pending_revision is not None
                    or (current['revisionId'] if current else None) != metadata['expectedHead']
                    or (current.get('snapshotSha256') if current else None) != metadata['expectedHeadSnapshotSha256']):
                raise StudioError('復元中に履歴またはエンジンが変わりました。未承認案は復元しません')
            kind = metadata['draftKind']
            candidate = {
                'kind': kind, 'design': design, 'scene': scene,
                'delta': (compare_scenes(head['scene'], scene) if kind == 'revision' else None),
                'engineSha': metadata['engineSha'], 'expectedHead': metadata['expectedHead'],
                'provider': metadata.get('provider', 'RESTORED_DRAFT'),
                'model': metadata.get('model', ''),
                'savedDraftPaths': [str(Path(filename).resolve())],
                'savedDraftSourceSha': metadata['sourceSha256'],
                'editScope': copy.deepcopy(metadata.get('editScope')),
            }
            if 'genericReview' in metadata:
                candidate['genericReview'] = copy.deepcopy(metadata['genericReview'])
            if kind == 'revision':
                candidate['parentId'] = metadata['parentId']
                candidate['parentGeometrySha256'] = metadata['parentGeometrySha256']
            if previous is not None:
                candidate['previousDraft'] = previous
                candidate['delta'] = compare_scenes(previous['scene'], scene)
            self._generic_prepared_request = None
            self.failed_generation = None
            self.pending_revision = candidate
            self.edit_scope = copy.deepcopy(candidate['editScope'])
            self.edit_scope_radius.set(str(self.edit_scope['radius']) if self.edit_scope else '2')
            self._update_edit_scope_label()
            self.view_mode.set('修正案（未承認）')
            self._refresh_view()
            self._refresh_buttons()
            self.caption.set(('保存済みの未承認' + ('修正案' if kind == 'revision' else '建築案')
                              + '「' + str(design.get('title', ''))[:80]
                              + '」を復元。承認されていません。'))
            self.status.set('SOURCE・3D形状・固定B143・承認済みHEADを照合済み。履歴とワールドは未変更です。')
        self._start('保存した未承認案を固定B143・履歴HEADと照合中', work, done)
        return True

    def _update_engine_label(self):
        sha=self.manager.active_sha
        self.engine_state.set('使用中: '+sha[:12]+'…  /  更新はコミットSHA固定' if self.manager.active_path
                              else '未導入 / 最初にB143を導入してください')
        self.generate_btn.configure(state='normal' if self.manager.active_path and not self.busy and self.pending_revision is None else 'disabled')
        self.sample_btn.configure(state='normal' if self.manager.active_path and not self.busy and self.pending_revision is None else 'disabled')
        self.install_btn.configure(state='normal' if not self.busy and not self.manager.active_path else 'disabled')
        self.check_btn.configure(state='normal' if not self.busy and self.pending_revision is None else 'disabled')
        self.rollback_btn.configure(state='normal' if not self.busy and self.pending_revision is None else 'disabled')
        self.apply_btn.configure(state='normal' if self.pending_sha and not self.busy and self.pending_revision is None else 'disabled')
        self._update_v11_version_label()
        if hasattr(self, 'cancel_btn'):
            self.cancel_btn.configure(state='normal' if self.busy and self._active_cancel_event is not None
                                      and not self._active_cancel_event.is_set() else 'disabled')
        self._refresh_buttons()

    def _current_is_generic_work(self):
        candidate = self.pending_revision
        if self._is_generic_new_draft(candidate):
            return True
        return (self.current_snapshot or {}).get('authoringMode') == GENERIC_AUTHORING_MODE

    def _update_v11_version_label(self):
        if not hasattr(self, 'v11_version_state'):
            return
        idle = not self.busy and self.pending_revision is None
        try:
            state = self.v11_versions.status()
            latest = self._v11_latest_candidate
            lines = ['StudioのV11実行版: 未接続（B143ローカル生成とは別）']
            if latest:
                lines.append(f"最新検出: {latest['version']} / {latest['sha'][:12]}…")
            else:
                lines.append('最新検出: 未確認')
            if state['selected']:
                version = state['selected_version'] or '版情報なし'
                lines.append(f"隔離候補: {version} / {state['selected'][:12]}…")
            else:
                lines.append('隔離候補: なし')
            lines.append('生成接続: 未接続。候補コードは実行せず、採用・施工にも使いません。')
            self.v11_version_state.set('\n'.join(lines))
            self.v11_check_btn.configure(state='normal' if idle else 'disabled')
            self.v11_install_btn.configure(state='normal' if idle and latest and
                latest['sha'] != state['selected'] else 'disabled')
            self.v11_rollback_btn.configure(state='normal' if idle and state['previous'] else 'disabled')
        except (OSError, ValueError, TypeError):
            self.v11_version_state.set('V11候補状態を確認できません / 生成未接続')
            self.v11_check_btn.configure(state='normal' if idle else 'disabled')
            self.v11_install_btn.configure(state='disabled')
            self.v11_rollback_btn.configure(state='disabled')

    def check_v11_update(self):
        if self.busy or self.pending_revision is not None:
            return
        def done(candidate):
            self._v11_latest_candidate = candidate
            self._update_v11_version_label()
            self.status.set('V11最新候補を検出しました。互換性・生成接続とは別に隔離取得できます。')
        self._start('V11の最新研究HEADを確認中（コードは取得・実行しません）',
                    latest_v11_commit, done, quiet=True)

    def install_v11_candidate(self):
        if self.busy or self.pending_revision is not None or not self._v11_latest_candidate:
            return
        candidate = dict(self._v11_latest_candidate)
        def done(path):
            self._update_v11_version_label()
            self.status.set('V11候補を隔離キャッシュへ取得しました。Studioの生成経路は未接続です。')
        self._start('V11候補をSHA固定で隔離取得・構造確認中（実行なし）',
                    lambda: self.v11_versions.install_candidate(
                        candidate['sha'], idle=True, version=candidate['version']), done)

    def rollback_v11_candidate(self):
        if self.busy or self.pending_revision is not None:
            return
        def done(sha):
            self._update_v11_version_label()
            self.status.set('隔離されたV11候補の選択を前版へ戻しました。生成接続は未接続です。')
        self._start('隔離V11候補を前版へ戻し中（実行版・B143は変更なし）',
                    lambda: self.v11_versions.rollback_candidate(idle=True), done)

    def _start(self, title, fn, callback=None, quiet=False, cancel_event=None):
        if self.busy:
            return
        # Prevent finalizers of previously closed Tk variables from executing
        # in this worker; Tcl is main-thread-affine.
        gc.collect()
        self.busy=True
        self._active_cancel_event=cancel_event
        self.status.set(title)
        self._update_engine_label()
        def work():
            try:
                result=fn()
                self.pending_events.put(('ok',title,result,callback,quiet,cancel_event))
            except Exception as e:
                kind='cancelled' if cancel_event is not None and cancel_event.is_set() else 'error'
                self.pending_events.put((kind,title,str(e),callback,quiet,cancel_event))
        threading.Thread(target=work,daemon=True).start()

    def _cancel_active_ai(self):
        token=self._active_cancel_event
        if token is None or token.is_set():
            return
        token.set()
        self.cancel_btn.configure(state='disabled')
        self.status.set('キャンセル要求済み：回答は破棄します。サーバー側の推論停止は未確認です。')

    def _poll(self):
        try:
            while True:
                item=self.pending_events.get_nowait()
                kind,title,result,callback,quiet=item[:5]
                cancel_event=item[5] if len(item)>5 else None
                if kind=='dispatch':
                    acknowledged=item[6] if len(item)>6 else None
                    if (cancel_event is not None and
                            self._active_cancel_event is cancel_event and
                            not cancel_event.is_set()):
                        self._active_cancel_event=None
                        self.cancel_btn.configure(state='disabled')
                        self.status.set('ローカルAIへの1回送信を開始します。所有監視・停止確認まで処理を続けます。')
                    if acknowledged is not None:
                        acknowledged.set()
                    continue
                if kind=='progress':
                    # A cancelled request can enqueue progress just before a new
                    # request begins. Ignore that stale message, not just the
                    # cancelled request's final response.
                    if (self.busy and (cancel_event is None or
                            (self._active_cancel_event is cancel_event
                             and not cancel_event.is_set()))):
                        self.status.set(str(result))
                    continue
                self.busy=False
                if cancel_event is not None:
                    was_cancelled=cancel_event.is_set() or kind=='cancelled'
                    if self._active_cancel_event is cancel_event:
                        self._active_cancel_event=None
                    if was_cancelled:
                        self.status.set('キャンセル済み：回答は破棄しました。サーバー側の推論停止は確認できません。')
                        self._update_engine_label()
                        continue
                if title.startswith(('Education直接読取', 'Education建築')):
                    self._education_running=False
                    self._education_building=False
                if kind=='error':
                    if title.startswith('Education直接読取') and '接続待機を中止しました' in str(result):
                        quiet=True
                    if quiet and title.startswith('GitHub'):
                        self.status.set('GitHub更新確認はオフラインです。導入済みエンジンは使えます。')
                    else:
                        self.status.set('失敗: '+str(result))
                    if not quiet:messagebox.showerror(title,str(result))
                else:
                    self.status.set('完了: '+title)
                    if callback:
                        try:callback(result)
                        except Exception as e:
                            self.status.set('表示に失敗: '+str(e))
                self._update_engine_label()
        except queue.Empty:
            pass
        if not self._closed:
            self._poll_after = self.after(120,self._poll)

    def _invalidate_scene(self):
        self._generic_prepared_request = None
        self.failed_generation = None
        self.edit_scope = None
        self.scene = None
        self.preview.show(None)
        self._sync_section_controls()
        self.export_btn.configure(state='disabled')
        self.delta = None
        self.pending_revision = None
        self.design = None
        self.current_snapshot = None
        self._refresh_buttons()

    def _refresh_buttons(self):
        ready = not self.busy and self.pending_revision is None
        new_draft = (self.pending_revision is not None
                     and self.pending_revision.get('kind') == 'new')
        can_repair = (ready and self.failed_generation is not None
                      and self.manager.active_path is not None)
        if can_repair:
            if not self.repair_generation_btn.winfo_manager():
                self.repair_generation_btn.pack(fill='x', pady=(0, 6), before=self.sample_btn)
            self.repair_generation_btn.configure(state='normal')
        elif self.repair_generation_btn.winfo_manager():
            self.repair_generation_btn.pack_forget()
        self.revise_btn.configure(
            state='normal' if self.manager.active_path and not self.busy and (
                (self.design and ready) or new_draft) else 'disabled',
            text=('この指示で未承認の作品案を修正' if new_draft else
                  'この指示で今の作品を修正' if self._current_is_generic_work() else
                  'この指示で今の建築を修正'))
        self.export_btn.configure(state='normal' if self.scene is not None and ready else 'disabled')
        can_undo_draft = (new_draft and not self.busy
                          and self.pending_revision.get('previousDraft') is not None
                          and self.manager.active_path is not None)
        can_undo_revision = (self.pending_revision is not None and not new_draft
                             and self.pending_revision.get('kind') == 'revision')
        can_restore_saved = (ready and self.current_snapshot is not None
                             and self.current_snapshot.get('parentId') is not None)
        self.restore_btn.configure(
            state='normal' if can_undo_draft or can_undo_revision or can_restore_saved else 'disabled',
            text=('修正前の案に戻す' if can_undo_draft else
                  '修正案を取り消す' if can_undo_revision else '前に戻す'))
        if hasattr(self, 'generic_prepare_btn'):
            self.generic_prepare_btn.configure(state='normal' if ready and self.manager.active_path and self.manager.active_sha == V11_ENGINE_SHA else 'disabled')
        if hasattr(self, 'generic_execute_btn'):
            prepared = getattr(self, '_generic_prepared_request', None)
            is_draft_revision = bool(prepared and prepared.get('studioDraftRevision'))
            context_ready = (self._is_generic_new_draft(self.pending_revision)
                             if is_draft_revision else self.pending_revision is None)
            can_execute_generic = bool(
                prepared and not prepared.get('studioExecutionAttempted')
                and not self.busy and context_ready and self.manager.active_path
                and self.manager.active_sha == V11_ENGINE_SHA)
            self.generic_execute_btn.configure(
                state='normal' if can_execute_generic else 'disabled')
        if hasattr(self, 'generic_terrain_box'):
            self.generic_terrain_box.configure(state='disabled' if self.busy else 'normal')
        can_import_draft_result = (not self.busy and self._is_generic_new_draft(self.pending_revision)
            and bool((getattr(self, '_generic_prepared_request', None) or {}).get('studioDraftRevision')))
        if hasattr(self, 'generic_accept_btn'):
            prepared = getattr(self, '_generic_prepared_request', None)
            compatible = bool(prepared and (
                can_import_draft_result if prepared.get('studioDraftRevision') else ready))
            self.generic_accept_btn.configure(
                state='normal' if compatible and self.manager.active_sha == V11_ENGINE_SHA
                and self.manager.active_path else 'disabled')
        self.import_v11_btn.configure(state='normal' if (ready or can_import_draft_result)
                                      and self.manager.active_path else 'disabled')
        if hasattr(self, 'compose_btn'):
            self.compose_btn.configure(state='normal' if not self.busy
                and self.manager.active_path and self.manager.active_sha == V11_ENGINE_SHA
                and (new_draft or (ready and self.design is not None and self.scene is not None))
                else 'disabled')
        self.open_draft_btn.configure(state='normal' if ready and self.manager.active_path else 'disabled')
        self.load_btn.configure(state='normal' if ready else 'disabled')
        self.browse_btn.configure(state='normal' if ready else 'disabled')
        self.approve_draft_btn.configure(state='normal' if not self.busy and self.pending_revision else 'disabled')
        self.reject_draft_btn.configure(state='normal' if not self.busy and self.pending_revision else 'disabled')
        self.export_draft_btn.configure(state='normal' if not self.busy and self.pending_revision
                                        and self.manager.active_path else 'disabled')
        self.compare_draft_btn.configure(state='normal' if not self.busy and self.pending_revision else 'disabled')
        if hasattr(self, 'generic_note_btn'):
            self.generic_note_btn.configure(state='normal' if not self.busy
                and 'genericReview' in (self.pending_revision or {}) else 'disabled')
        scope_editable = not self.busy and not self._revision_scope_locked()
        self.edit_scope_btn.configure(state='normal' if scope_editable and self.preview.scene else 'disabled')
        self.clear_edit_scope_btn.configure(state='normal' if scope_editable and self.edit_scope is not None else 'disabled')
        self._refresh_detail_edit_button()
        self.edit_scope_radius_box.configure(state='normal' if scope_editable and self.preview.scene else 'disabled')
        if self.pending_revision is not None:
            saved_current = (self.pending_revision.get('savedDraftSourceSha')
                             == (self.pending_revision.get('scene') or {}).get('sourceSha256'))
            self.reviewbar_label.configure(text=(
                ('新規案・保存済み（未承認）' if saved_current else '新規案・未保存')
                if new_draft else
                ('修正案・保存済み（未承認）' if saved_current else '未承認の修正案')))
            self.export_draft_btn.configure(
                text='未承認案を保存し直す' if saved_current else '未承認の案を保存')
            self.approve_draft_btn.configure(text='承認・保存' if new_draft else '修正案を承認')
            self.compare_draft_btn.configure(
                state='normal' if not self.busy and (self.scene is not None
                    or self.pending_revision.get('previousDraft') is not None) else 'disabled')
        self.edu_live_btn.configure(state='normal' if not self.busy else 'disabled')
        self.edu_btn.configure(state='normal' if (FORMAL_ART_ADOPTION_VERIFIED and ready
            and self.current_snapshot is not None and self.scene is not None
            and self.design is not None and self.manager.active_path is not None) else 'disabled',
            text='Minecraft Educationに建てる' if FORMAL_ART_ADOPTION_VERIFIED else
                 '正式ART採用前は施工不可')
        self.edu_stop_btn.configure(state='normal' if self._education_running else 'disabled',
            text='施工を中止' if self._education_building else '読取待機を停止')
        self.gpu_view_btn.configure(state='normal' if not self.busy and self.preview.scene else 'disabled',
                                    text='軽量3Dに切替' if isinstance(self.preview, NativeVoxelPreview) else '高精細3D（アプリ内）')
        self.unload_btn.configure(state='normal' if not self.busy and bool(self.model.get().strip()) else 'disabled')
        self.models_btn.configure(state='normal' if not self.busy else 'disabled')
        if hasattr(self, 'model_advisor_btn'):
            self.model_advisor_btn.configure(state='disabled' if self.busy else 'normal')
        self.model_box.configure(state='normal' if not self.busy else 'disabled')
        self.provider_box.configure(state='readonly' if not self.busy else 'disabled')
        if self.pending_revision is not None and not self._reviewbar_visible:
            self.reviewbar.pack(fill='x', before=self.viewer_host, pady=(0, 9))
            self._reviewbar_visible = True
        elif self.pending_revision is None and self._reviewbar_visible:
            self.reviewbar.pack_forget()
            self._reviewbar_visible = False

    def _coords(self):
        try:
            tokens = self.place_xyz.get().replace(',', ' ').split()
            if len(tokens) != 3:
                raise ValueError('expected 3')
            coordinates = tuple(int(t) for t in tokens)
            if any(abs(x) > 30000000 for x in coordinates):
                raise ValueError('beyond bounds')
            return coordinates
        except ValueError as exc:
            raise StudioError('予定位置は X Y Z の整数3個で入力してください') from exc

    def _on_anchor_changed(self, *_):
        # Editing the anchor must immediately retire the old overlay. Otherwise
        # users could mistake an old position's terrain for the newly typed XYZ.
        if self._closed or self.terrain is None or self.view_mode.get()!='地形＋作品':
            return
        self.terrain_report = None
        self.preview.show(self.scene)
        self.status.set('予定位置を変更しました。古い地形の重ね合わせを解除しました。新しい位置では.mcworldを再読取してください。')

    def _queue_section_change(self):
        # A 160,000-cell source can be expensive to mesh. Do not rebuild the
        # scene for every mouse-move while a floor slider is being dragged.
        if self._closed:
            return
        if self._section_after is not None:
            self.after_cancel(self._section_after)
        self._section_after = self.after(100, self._apply_queued_section)

    def _apply_queued_section(self):
        self._section_after = None
        self._section_changed()

    def _section_changed(self):
        # Renderer-only section; SOURCE remains immutable.
        if self._closed or not hasattr(self,'preview'):
            return
        level = self.section_level.get() if self.section_enabled.get() else None
        axis = self.section_axis.get().lower()
        side = 'low' if self.section_side.get() == '低い側' else 'high'
        if hasattr(self,'section_scale'):
            self.section_scale.configure(state='normal' if self.section_enabled.get() and self.preview.scene else 'disabled')
        if hasattr(self.preview, 'set_section'):
            self.preview.set_section(axis, level, side)
        else:
            self.preview.set_cut_level(level if axis == 'y' else None)

    def _view_section_face(self):
        if not self.section_enabled.get() or not self.preview.scene:
            self.status.set('内部を見るには「断面表示」を有効にしてください。SOURCEと履歴は変更されません。')
            return
        axis = self.section_axis.get().lower()
        side = 'low' if self.section_side.get() == '低い側' else 'high'
        self.preview.view_section_face(axis, side)
        if self._large_preview is not None:
            try:
                if self._large_preview.winfo_exists():
                    self._large_preview.view_section_face(axis, side)
            except tk.TclError:
                self._large_preview = self._large_preview_window = None
        self.status.set('表示を断面の正面に合わせました。セル・SOURCE・履歴は変更されません。')

    def _sync_section_controls(self):
        # Use the currently displayed scene bounds on the selected axis.
        scene = self.preview.scene
        bounds = scene.get('bounds') if isinstance(scene,dict) else None
        if not isinstance(bounds,dict):
            self.section_scale.configure(state='disabled')
            if hasattr(self.preview, 'set_section'):
                self.preview.set_section(self.section_axis.get().lower(), None)
            else:
                self.preview.set_cut_level(None)
            return
        axis = self.section_axis.get().upper()
        low, high = bounds.get('min'+axis), bounds.get('max'+axis)
        if type(low) is not int or type(high) is not int or low>high:
            self.section_scale.configure(state='disabled')
            if hasattr(self.preview, 'set_section'):
                self.preview.set_section(axis.lower(), None)
            else:
                self.preview.set_cut_level(None)
            return
        previous_level = self.section_level.get()
        self.section_scale.configure(from_=low,to=high,
                                     state='normal' if self.section_enabled.get() else 'disabled')
        # A newly opened building may have different floor bounds. Avoid
        # dragging a stale section level outside its actual extent.
        if previous_level<low or previous_level>high:
            self.section_level.set((low+high)//2)
        self._section_changed()

    def toggle_draft_comparison(self):
        """A/B review using the SAME camera and section; no history writes."""
        if self.pending_revision is None or self.busy:
            return
        if self.view_mode.get() == '修正案（未承認）':
            self.view_mode.set('作品のみ')
        else:
            self.view_mode.set('修正案（未承認）')
        self._refresh_view(preserve_camera=True)

    def _show_view_scene(self, scene, *, preserve_camera: bool):
        if preserve_camera:
            self.preview.show(scene, preserve_camera=True)
        else:
            self.preview.show(scene)

    def _refresh_view(self, *, preserve_camera: bool = False):
        candidate = self.pending_revision
        if not self.scene and not candidate:
            self.preview.show(None)
            self._sync_section_controls()
            return
        mode = self.view_mode.get()
        active_scene = candidate['scene'] if candidate else self.scene
        active_delta = candidate['delta'] if candidate else self.delta
        previous_draft = candidate.get('previousDraft') if candidate else None
        if mode == '修正案（未承認）':
            self._show_view_scene(active_scene, preserve_camera=preserve_camera)
            if candidate is None:
                self.status.set('未承認の修正案はありません。承認済み設計を表示しています。')
        elif mode == '変更差分':
            if candidate is not None and candidate.get('kind') == 'new' and previous_draft is None:
                # A new project has no comparable parent. Showing the old
                # approved building here looks like the NEW candidate and can
                # lead to approving an unseen design.
                self._show_view_scene(active_scene, preserve_camera=preserve_camera)
                self.status.set('新規生成案には比較元がありません。未承認の作品を表示しています。')
            elif active_delta is None or not any(active_delta['counts'][p] for p in ('added','removed','replaced')):
                self._show_view_scene(active_scene, preserve_camera=preserve_camera)
                self.status.set('変更差分がありません。通常モデルを表示します。')
            else:
                self._show_view_scene(diff_preview_scene(active_delta, active_scene), preserve_camera=preserve_camera)
        elif mode == '地形＋作品':
            if self.terrain is None:
                # For new drafts, do not fall back to an unrelated previously
                # approved building when terrain has not yet been imported.
                unmerged = active_scene if candidate and candidate.get('kind') == 'new' else (self.scene or active_scene)
                self._show_view_scene(unmerged, preserve_camera=preserve_camera)
                self.status.set('地形ブロックは未読取です。.mcworldの読み込みを先に行ってください')
            else:
                try:
                    merged, self.terrain_report = create_overlay_scene(self.terrain, active_scene, self._coords())
                    self._show_view_scene(merged, preserve_camera=preserve_camera)
                    r=self.terrain_report
                    self.status.set('地形照合（未施工）：既存ブロック重複候補 '+str(r['potentialTerrainIntersections'])+
                                    ' / 確認済み空気 '+str(r['projectedKnownAir'])+
                                    ' / 読取不能 '+str(r['projectedUnreadable'])+
                                    ' / 読取範囲外 '+str(r['projectedOutsideSample'])+
                                    ' / 位置を確認できないセル '+str(r['projectedLegacyUnverified']))
                except StudioError as exc:
                    unmerged = active_scene if candidate and candidate.get('kind') == 'new' else (self.scene or active_scene)
                    self._show_view_scene(unmerged, preserve_camera=preserve_camera)
                    self.status.set(str(exc))
        else:
            comparison = previous_draft['scene'] if previous_draft else (self.scene or active_scene)
            self._show_view_scene(comparison, preserve_camera=preserve_camera)
        self._sync_section_controls()
        if self.pending_revision is not None:
            self.compare_draft_btn.configure(
                text='修正案を見る' if mode == '作品のみ' else
                     ('修正前の案を見る' if previous_draft else '元の作品を見る'))

    def _start_education_server(self):
        if not FORMAL_ART_ADOPTION_VERIFIED:
            return
        # Start accepting Minecraft connections while the GUI is open, not at
        # the moment Build is pressed. The pairing command is needed once per
        # Minecraft connection; subsequent builds are one-click.
        def start():
            try:self._education_session.ensure_started()
            except Exception as exc:
                self.pending_events.put(('progress','Education建築',
                    'Education接続未準備: '+str(exc),None,True,None))
        threading.Thread(target=start,daemon=True).start()

    def start_education_build(self):
        """One button to place the selected, approved SOURCE in Minecraft Education."""
        if not FORMAL_ART_ADOPTION_VERIFIED:
            messagebox.showwarning('正式ART採用が必要', ART_ADOPTION_HOLD, parent=self)
            return
        if self.busy or self._education_running or self.pending_revision is not None:
            return
        if not self.current_snapshot or not self.scene or not self.design:
            messagebox.showwarning('建築を選択', 'まずSOURCEを3Dで確認し、承認・保存してください。')
            return
        try:
            origin = ((0, 64, 0) if self.use_player_position.get() else
                      parse_probe_coordinates(self.place_xyz.get().replace(',', ' ')))
        except StudioError as exc:
            messagebox.showerror('建築位置', str(exc))
            return
        engine = self.manager.active_path
        design = copy.deepcopy(self.design)
        displayed_source = self.scene['sourceSha256']
        displayed_geometry = self.scene['geometrySha256']
        placement_by_player = self.use_player_position.get()
        self._education_cancel.clear()
        self._education_running = True
        self._education_building = True
        def work():
            verified = run_bridge(engine, design)
            if (verified['sourceSha256'] != displayed_source or
                    verified['geometrySha256'] != displayed_geometry):
                raise StudioError('表示中のSOURCEと固定B143の再検証結果が一致しません')
            payload = build_payload(verified, origin, use_player_position=placement_by_player)
            def progress(msg):
                self.pending_events.put(('progress', 'Education建築', msg, None, True, None))
            return run_education_build(payload, stop=self._education_cancel,
                                       on_progress=progress, session=self._education_session)
        def done(result):
            self.status.set(f'Educationのコマンド確認済み：{result["confirmedBlocks"]:,}セル')
            messagebox.showinfo('Minecraft Educationへの建築',
                f'ゲームのコマンド応答で{result["confirmedBlocks"]:,}セルの配置を確認しました。\n'
                f'実行記録: {result["receiptPath"]}\n\n'
                'ゲーム内の見た目を確認してください。独立した全ブロック読戻しは未実施です。')
        self._start('Education建築：配置中', work, done)
        self.status.set('Educationへ建築を送信しています。未接続ならゲーム内で /wsserver 127.0.0.1:8001 を一度だけ実行')

    def start_education_readonly(self):
        """User-initiated test-world transport. Never performs Minecraft writes."""
        if self.busy or self._education_running:
            return
        try:
            pos=parse_probe_coordinates(self.place_xyz.get().replace(',',' '))
        except StudioError as exc:
            messagebox.showerror('読取位置の確認',str(exc))
            return
        if not messagebox.askyesno('Educationの安全な読取',
                '専用テストワールドの既存オーク階段を確認します。\n'
                f'指定 XYZ: {pos[0]} {pos[1]} {pos[2]}\n\n'
                '読み取り専用testforblockを最大5件送信します。\n'
                '建築、削除、ワールドデータの編集は行いません。\n'
                'Minecraft実機の状態認証や施工許可にはなりません。\n\n'
                '読み取り待機を開始しますか？'):
            return
        self._education_cancel.clear()
        self._education_running=True
        def done(report):
            label=report['outcome']
            value=report['provisionalStateValue']
            messagebox.showinfo('Education読み取り診断（未認証）',
                f'対象XYZ: {report["coords"]}\n'
                f'結果: {label}\n方向候補: {value if value is not None else "不明"}\n'
                f'保存先: {report["readbackPath"]}\n\n'
                '照合は設計・建築認証ではありません。\nワールド書き込み0。')
            self.status.set('Education読取診断を保存しました（状態は独立認証していません）。')
        self._start('Education直接読取：指定階段5照合を待機中',
                    lambda:run_education_readonly(pos,stop=self._education_cancel),done,quiet=False)
        self.status.set('Educationで /wsserver 127.0.0.1:8000 を実行 → チャットに !mab-read （テストワールドのみ）')
        messagebox.showinfo('Minecraft Educationでの操作',
            '1. 専用テストワールドを開いてください。\n'
            '2. ゲーム内コマンド: /wsserver 127.0.0.1:8000\n'
            '3. 接続後、チャットに !mab-read と送ってください。\n\n'
            '接続タイムアウトは約2分半。既存B134等の8000番ポートを使うソフトは終了してください。\n'
            '※ 自動操作・施工はありません。いつでも「読取待機を停止」できます。')

    def stop_education_readonly(self):
        if self._education_running:
            self._education_cancel.set()
            self.status.set('Education処理の停止を要求しました。施工中なら一部のブロックが残る可能性があります。')

    def import_education_diagnostic(self):
        # Existing B134 connector does the real read-only WebSocket probing.
        # Studio only accepts its diagnostic report; it never generates commands.
        filename=filedialog.askopenfilename(title='MAB B134の読み取り専用診断JSON',
                                              filetypes=[('JSON診断','*.json')])
        if not filename:
            return
        def done(report):
            messagebox.showinfo('Education B134読取診断（外部結果）',
                '対象XYZ: '+str(report['coords'])+'\n'
                '結果: '+report['outcome']+'\n'
                '方向候補: '+str(report['provisionalStateValue'])+'\n\n'
                'これは外部診断JSONの形式検査のみです。\n'
                'StudioからのMinecraft接続・実ワールドのブロック認証・施工は未実施です。')
            self.status.set('B134外部診断の形式検査が完了しました。ワールド未変更。')
        self._start('B134読み取り専用結果を安全検査中',
                    lambda:import_b134_readback(filename),done)

    def import_terrain(self):
        if self.pending_revision is not None:
            messagebox.showwarning('未承認の修正案', '先に修正案を承認または却下してください。')
            return
        filename = filedialog.askopenfilename(title='Minecraft Educationからエクスポートした.mcworldを選択',
                                              filetypes=[('Minecraft World','*.mcworld')])
        if not filename:
            return
        try: anchor = self._coords()
        except StudioError as e:
            messagebox.showerror('予定位置XYZ',str(e)); return
        # Prefer observing foundation and the above-ground building over
        # spending half the vertical sample on blocks beneath the foundation.
        # MAX_SAMPLE_VOLUME and the 32-cell per-axis cap remain unchanged.
        if self.scene is not None:
            bounds = self.scene['bounds']
            width = bounds['maxX']-bounds['minX']+1
            depth = bounds['maxZ']-bounds['minZ']+1
            story_height = bounds['maxY']-bounds['minY']+1
            sample_size = min(32,max(24,width,depth))
            sample_height = min(32,max(24,story_height+4))
            scan_center=(anchor[0],anchor[1]+sample_height//2-4,anchor[2])
        else:
            sample_size=24
            sample_height=24
            scan_center=anchor
        def work():
            metadata = inspect_mcworld(filename)
            try:
                terrain = read_mcworld_terrain(metadata, scan_center,
                    size=sample_size, height=sample_height, planned_anchor=anchor)
                return metadata, terrain, None
            except StudioError as exc:
                return metadata, None, str(exc)
        def done(result):
            metadata, terrain, issue = result
            self.terrain_archive, self.terrain = metadata, terrain
            self.view_mode.set('地形＋作品')
            if terrain is None:
                self.status.set('ZIP検査成功: ' + metadata['worldName'] + '。地形は未読取: ' + str(issue))
                messagebox.showwarning('地形ブロックは未読取',
                                       'エクスポートされたワールド構造を確認しました。\nただし、地形ブロックはまだ取得できていません。\n' + str(issue))
            else:
                self._refresh_view()
                self.caption.set('実地形スナップショット: ' + metadata['worldName'] +
                                 ' / 既知ブロック: ' + str(len(terrain['cells'])) +
                                 ' / 読取領域: ' + str(terrain['size']) +
                                 ' / 未読取: ' + str(terrain['unknown']) + '（Minecraft未変更）')
        self._start('安全なコピーから.mcworld地形を解析中', work, done)

    def install_baseline(self):
        if self.pending_revision is not None:
            return
        self._startup()

    def save_branch(self):
        try:
            prior = self.manager.state.get('tracked_branch', DEFAULT_BRANCH)
            self.manager.save_branch(self.branch.get().strip())
            if prior != self.branch.get().strip():
                self.pending_sha = None
                self._update_engine_label()
            self.status.set('追跡ブランチを保存。アプリは自動で本体を書き換えません。')
        except Exception as e:messagebox.showerror('入力エラー',str(e))

    def check_update(self,silent=False):
        try:self.manager.save_branch(self.branch.get().strip())
        except StudioError as e:
            if not silent:messagebox.showerror('追跡ブランチ',str(e))
            return
        target_branch = self.branch.get().strip()
        def done(sha):
            if self.branch.get().strip() != target_branch:
                self.pending_sha = None
                self.status.set('追跡先が変わったため更新候補を破棄しました。再確認してください。')
                return
            if sha == self.manager.active_sha:
                self.pending_sha=None
                self.status.set('GitHub確認：現在のエンジンは追跡ブランチと同じSHAです。')
            elif sha != BASELINE_SHA:
                # A branch moving is not an engine security/compatibility review.
                # Show the newer commit for awareness, but do not offer to apply
                # it through the single-file approved B143 installer.
                self.pending_sha=None
                self.status.set('MABの新しいコミット '+sha[:12]+'… を検出。Studioで未審査のため導入保留（旧版は継続使用可）。')
            else:
                self.pending_sha=sha
                self.status.set('審査済みB143の更新候補: '+sha[:12]+'…  手動適用まで切り替えません。')
            self._update_engine_label()
        self._start('GitHubの最新コミットを確認中',lambda:branch_sha(target_branch),done,quiet=silent)

    def install_pending(self):
        sha=self.pending_sha
        if not sha or sha==self.manager.active_sha:
            return
        if sha != BASELINE_SHA:
            messagebox.showerror('更新保留','未審査のMABコミットは適用できません。')
            return
        self._start('更新候補を隔離導入しSOURCE互換性を検証中',lambda:self.manager.install(sha),
                    lambda r:(setattr(self,'pending_sha',None),self._invalidate_scene(),
                              self._update_engine_label(),self.caption.set('更新適用済み。以前のエンジンへ復元できます。')))

    def rollback(self):
        self._start('旧エンジンを検証して復元中',self.manager.rollback,
                    lambda sha:(self._invalidate_scene(),self.caption.set('復元しました: '+sha[:12]+'…')))

    def _remember_model_choice(self):
        # Only the model identifier is remembered. Never load the model, run
        # inference, or persist a user prompt as a side effect of choosing it.
        save_local_choice(self.manager.root,self.llm_provider.get(),self.model.get().strip())

    def _update_model_details(self, *_):
        provider = self.llm_provider.get()
        catalog = self._model_catalog if provider == self._model_catalog_provider else {}
        self.model_details.set(describe_model(provider, self.model.get().strip(), catalog))

    def _provider_changed(self):
        self._model_catalog = {}
        self._model_catalog_provider = None
        self.model.set('')
        self._remember_model_choice()
        self.refresh_models()

    def refresh_models(self):
        provider=self.llm_provider.get()
        def done(catalog):
            if self.llm_provider.get()!=provider:
                return  # provider changed during request, never cross-assign IDs
            self._model_catalog = catalog
            self._model_catalog_provider = provider
            names = list(catalog)
            self.model_box['values']=names
            self._update_model_details()
            chosen=self.model.get().strip()
            if names and not chosen:
                preferred = default_installed_model(provider, names)
                if preferred:
                    self.model.set(preferred)
                    self._remember_model_choice()
                else:
                    self.status.set('現行汎用実行候補がありません。PC性能・モデル比較から明示的に選択してください。')
                    return
            elif names and chosen not in names:
                self.status.set('以前のモデル '+chosen[:45]+' が現在の一覧にありません。使うモデルを選び直してください。')
                return
            self.status.set(f'{provider}: {len(names)}件のモデルを取得。一覧には未ロードも含まれます。ファイル容量は必要RAM/VRAMではありません。')
        self._start(provider+'のモデル一覧を取得中',lambda:read_model_catalog(provider),done,quiet=True)

    def show_model_advisor(self):
        """Inspect local hardware and the installed catalog without model loading."""
        if self.busy or self._closed:
            return
        provider = self.llm_provider.get()
        def work():
            hardware = inspect_hardware()
            try:
                return hardware, read_model_catalog(provider), ''
            except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
                return hardware, {}, str(exc)[:200]

        def done(result):
            if self._closed or self.llm_provider.get() != provider:
                return
            hardware, catalog, note = result
            self._model_catalog = catalog
            self._model_catalog_provider = provider
            self.model_box['values'] = list(catalog)
            self._update_model_details()
            rows = compare_models(provider, catalog, hardware)
            popup = tk.Toplevel(self)
            popup.title('PC性能・ローカルAIモデル比較')
            popup.geometry('1000x530')
            popup.minsize(600, 400)
            popup.transient(self)
            body = ttk.Frame(popup, padding=12)
            body.pack(fill='both', expand=True)
            ttk.Label(body, text=hardware_text(hardware), justify='left',
                      wraplength=850).pack(fill='x', pady=(0, 10))
            if note or not rows:
                ttk.Label(body, text=(provider + '：モデル情報未取得。' + note)
                          if note else provider + '：利用可能なモデル一覧は空です。',
                          wraplength=850).pack(fill='x', pady=(0, 6))
            if rows and not any(row['baseline'] for row in rows):
                ttk.Label(body, text='現行の品質比較基準 Qwen3:14B（Ollama）はこの一覧にありません。'
                          '別モデルの選択は設定のみで、汎用生成の動作保証ではありません。',
                          wraplength=850).pack(fill='x', pady=(0, 6))
            table_frame = ttk.Frame(body)
            table_frame.pack(fill='both', expand=True)
            columns = ('name', 'size', 'ram', 'comparison', 'route', 'parameters', 'quantization')
            table = ttk.Treeview(table_frame, columns=columns, show='headings',
                                 selectmode='browse')
            for column, title, width in zip(columns,
                    ('モデル', '容量 GiB', 'RAMとの比較', 'NVIDIA VRAMとの比較',
                     '汎用実行', 'パラメータ', '量子化'),
                    (180, 85, 225, 250, 195, 95, 85)):
                table.heading(column, text=title)
                table.column(column, width=width, stretch=False)
            vs = ttk.Scrollbar(table_frame, orient='vertical', command=table.yview)
            hs = ttk.Scrollbar(table_frame, orient='horizontal', command=table.xview)
            table.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
            table.grid(row=0, column=0, sticky='nsew')
            vs.grid(row=0, column=1, sticky='ns')
            hs.grid(row=1, column=0, sticky='ew')
            table_frame.rowconfigure(0, weight=1)
            table_frame.columnconfigure(0, weight=1)
            for index, row in enumerate(rows):
                size = row['sizeBytes']
                table.insert('', 'end', iid=str(index), values=(
                    row['name'], f'{size/GIB:.1f}' if size is not None else '不明',
                    row['ramComparison'], row['comparison'], row['route'],
                    row['parameters'] or '不明', row['quantization'] or '不明'))
                if row['name'] == self.model.get().strip():
                    table.selection_set(str(index))
                    table.see(str(index))

            def apply():
                selected = table.selection()
                if not selected:
                    return
                if (self.busy or self._closed or self.llm_provider.get() != provider
                        or self._model_catalog_provider != provider or self._model_catalog != catalog):
                    messagebox.showwarning('モデル比較', '現在のモデル一覧が変わりました。比較を開き直してください。', parent=popup)
                    return
                row = rows[int(selected[0])]
                if not row['baseline'] and not messagebox.askyesno(
                        '汎用実行未対応', 'このモデルは汎用生成・修正の実行候補として未検証です。'
                        '選択だけ保存しますか？推論は開始しません。', parent=popup):
                    return
                try:
                    save_local_choice(self.manager.root, provider, row['name'])
                except (StudioError, OSError, ValueError) as exc:
                    messagebox.showerror('モデル設定', str(exc), parent=popup)
                    return
                self.model.set(row['name'])
                self.status.set('モデル選択のみ保存しました。自動ロード・推論はしていません。')
                popup.destroy()

            buttons = ttk.Frame(body)
            buttons.pack(fill='x', pady=(8, 0))
            ttk.Button(buttons, text='閉じる', command=popup.destroy).pack(side='right')
            ttk.Button(buttons, text='選択したモデルを使う（設定のみ）', command=apply,
                       state='normal' if rows else 'disabled').pack(side='right', padx=(0, 8))
        self._start('PC性能とモデル一覧を読取中（推論なし）', work, done)

    def unload_selected_model(self):
        # A click targets one exact loaded model, never every loaded model.
        # The busy gate prevents this app from unloading its own in-flight request.
        if self.busy:
            messagebox.showwarning('アンロードを保留',
                '生成や検証が実行中です。終了後にアンロードできます。')
            return
        provider = self.llm_provider.get()
        model = self.model.get().strip()
        if not model:
            messagebox.showwarning('モデル未選択', 'アンロードするモデルを選択してください。')
            return
        def done(report):
            self.status.set(provider + ' の ' + model + ' をアンロードしました。別のモデルには触れていません。')
            # Retain the chosen ID for convenient future reload; never silently load.
        self._start('選択したローカルAIモデルをメモリからアンロード中',
                    lambda: unload_local_model(provider, model), done)

    def diagnose(self):
        provider = self.llm_provider.get()
        def done(report):
            if self.llm_provider.get() == provider and report['models']:
                self.model_box['values'] = report['models']
                if not self.model.get().strip():
                    preferred = default_installed_model(provider, report['models'])
                    if preferred:
                        self.model.set(preferred)
                        self._remember_model_choice()
            messagebox.showinfo('MAB Studio 接続診断（読み取りのみ）', readiness_text(report))
            self.status.set('接続診断完了：MAB / Node / ローカルAIのみ。Minecraft未接続。')
        self._start('MAB SOURCEとローカルAIの読み取り診断中',
                    lambda: check_local_setup(self.manager,provider),done)

    def _confirm_replace_failed_generation(self):
        """Warn only when an explicit new proposal could replace a repairable one.

        Keep the rejected candidate until a *new* candidate is actually shown;
        provider failures, cancelled requests, and file errors cannot erase it.
        """
        if self.failed_generation is None:
            return True
        return messagebox.askyesno(
            '修正待ちのAI案',
            'B143で不合格になったAI案が修正待ちです。\n'
            '別の案が生成・読み込みできた場合、この不合格案に戻れなくなります。\n'
            '新しい案へ進みますか？', parent=self)

    def _refresh_v11_github_feed(self):
        # Never call GitHub on Tk's UI thread or interfere with local inference.
        try:
            sync_v11_github_ready_source(self.manager.root)
        except (OSError, ValueError, StudioError):
            pass  # Offline/no compatible publisher is not a Studio failure.
        finally:
            self._v11_remote_running = False

    def _check_v11_ready_source(self):
        # File discovery only: no model inference, SOURCE compiler or history
        # mutation. A new V11 research commit alone is NOT a compatible release.
        if self._closed:
            return
        # An explicit GitHub SOURCE publication is separate from unreviewed
        # research code. A background poll every >=10 minutes never blocks UI.
        if (not self._v11_remote_running and
                time.monotonic() - self._v11_remote_last_check >= 600):
            self._v11_remote_running = True
            self._v11_remote_last_check = time.monotonic()
            threading.Thread(target=self._refresh_v11_github_feed,
                             name='MABStudio-V11-readonly-feed', daemon=True).start()
        try:
            ready = newest_v11_ready_source(self.manager.root, self._v11_seen_sha)
            run_ready = newest_v11_ready_run(self.manager.root, self._v11_seen_run_sha)
            self._v11_ready = ready
            self._v11_run_ready = run_ready
            if run_ready:
                self.v11_ready_btn.configure(text='R125生成結果を固定B143で確認: ' + run_ready[2])
                if not self.v11_ready_btn.winfo_manager():
                    self.v11_ready_btn.pack(anchor='w', pady=(3, 0))
            elif ready:
                self.v11_ready_btn.configure(text='V11の新しい案を確認: ' + ready[2][:18])
                if not self.v11_ready_btn.winfo_manager():
                    self.v11_ready_btn.pack(anchor='w', pady=(3, 0))
            elif self.v11_ready_btn.winfo_manager():
                self.v11_ready_btn.pack_forget()
        except (OSError, ValueError):
            # The GUI continues to work when a sync drive is offline.
            pass
        self._v11_watch_after = self.after(120000, self._check_v11_ready_source)

    def import_latest_v11_source(self):
        if self._v11_run_ready:
            return self.import_latest_v11_run()
        ready = self._v11_ready
        if not ready or self.busy or self.pending_revision is not None:
            return
        # If a cloud sync replaced the file after discovery, let the next
        # poll inspect the new proposal rather than importing unseen bytes.
        try:
            import hashlib
            if hashlib.sha256(ready[0].read_bytes()).hexdigest() != ready[1]:
                self._v11_ready = None
                self.v11_ready_btn.pack_forget()
                return
        except OSError:
            self._v11_ready = None
            self.v11_ready_btn.pack_forget()
            return
        def on_loaded():
            self._v11_seen_sha = ready[1]
            self._v11_ready = None
            self.v11_ready_btn.pack_forget()
        self._import_v11_filename(str(ready[0]), on_imported=on_loaded)

    def import_latest_v11_run(self):
        """Review a completed V11 report through the existing ready-feed button."""
        ready = self._v11_run_ready
        if not ready or self.busy or self.pending_revision is not None:
            return
        engine = self.manager.active_path
        if engine is None:
            messagebox.showwarning('固定B143未導入', 'V11結果の受入には確認済みB143が必要です。')
            return
        if not self._confirm_replace_failed_generation():
            return
        try:
            previous = self.history.head()
            expected_head_id = previous['revisionId'] if previous else None
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('履歴保護', '保存履歴を確認できません: ' + str(exc))
            return
        engine_sha = self.manager.active_sha

        def work():
            import hashlib
            report_path = ready[0] / 'RUN_REPORT.json'
            if report_path.is_symlink() or hashlib.sha256(report_path.read_bytes()).hexdigest() != ready[1]:
                raise StudioError('V11実行レポートが監視後に変わりました。次回確認まで保留します')
            result = read_v11_run(
                ready[0], load_design=lambda p: read_external_b143_source(p, allow_v11_shapes=engine_sha == V11_ENGINE_SHA),
                compile_design=lambda design: run_bridge(engine, design))
            if result['reportSha256'] != ready[1]:
                raise StudioError('V11実行レポートが読み込み中に置き換わりました')
            return result

        def done(result):
            if self.manager.active_sha != engine_sha:
                raise StudioError('固定B143が受入中に変わりました。V11候補を破棄しました')
            report = result['report']
            self._hold_generated_candidate(
                result['design'], result['scene'], 'V11_R125_CANDIDATE',
                str(report['model']), expected_head_id)
            # Keep private provenance attached to the in-memory proposal only.
            # The source handoff and all original V11 output files stay in place.
            self.pending_revision['v11Run'] = {
                'directory': str(ready[0]), 'reportSha256': result['reportSha256'],
                'requestSha256': report['requestSha256'],
                'originalSha256': report['originalSha256'],
                'sourceSha256': report['sourceSha256'],
                'geometrySha256': report['geometrySha256'],
                'provenance': result['provenance'],
            }
            self._v11_seen_run_sha = ready[1]
            self._v11_run_ready = None
            self.v11_ready_btn.pack_forget()
            self.caption.set('V11 R125の新規生成候補 | 固定B143合格 | 未承認・未保存。')
            self.status.set('V11の要求・原回答・SOURCE診断を同じ実行フォルダに保持。'
                            'Studio側で固定B143を再検証しました。承認・履歴登録・ART施工は未実施。')
        self._start('V11実行結果の証跡照合・固定B143再検証中', work, done)

    def open_v11_review(self):
        """Open a saved V11 run in a separate read-only VTK review window."""
        if self.busy:
            return
        if not native_dependencies_available():
            messagebox.showwarning('VTKレビューを開けません',
                'V11レビュー専用表示にはネイティブVTKとPillowが必要です。'
                '通常プロジェクトの3D状態は変更していません。', parent=self)
            return
        initial = Path.home() / 'Documents' / 'Codex'
        filename = filedialog.askdirectory(
            title='保存済みV11 R125 runフォルダを選択（レビュー専用）',
            initialdir=str(initial if initial.is_dir() else Path.home()))
        if not filename:
            return
        run_dir = Path(filename)

        def work():
            return read_v11_review(run_dir, expected_model='qwen3:14b')

        def done(result):
            self._show_v11_review(result)

        self._start('保存済みV11 SOURCEをレビュー専用コンパイラで照合中',
                    work, done)

    def _show_v11_review(self, result):
        """Render a review scene in an isolated Toplevel; never set Studio state."""
        if (result.get('status') != 'V11_REVIEW_ONLY'
                or result.get('formalB143Verified') is not False
                or result.get('constructionApproved') is not False
                or result.get('artAdopted') is not False):
            raise StudioError('V11レビュー専用の安全ラベルが一致しません')
        popup = tk.Toplevel(self)
        popup.title('V11レビュー専用 — 固定B143未合格・施工不可')
        popup.geometry('1040x760')
        popup.minsize(760, 560)
        panel = ttk.Frame(popup, padding=10)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='V11 REVIEW ONLY  |  固定B143未合格  |  ART未採用  |  施工不可',
                  style='Section.TLabel').pack(anchor='w')
        ttk.Label(panel,
                  text=('V11生成元の実行SHAは保存レポートに記録されていません。'
                        '下記レビュー用コンパイラでSOURCE/geometry SHAを再照合しました。'),
                  style='Muted.TLabel', wraplength=980).pack(anchor='w', pady=(3, 6))
        details = ('報告モデル: ' + result['model'] +
                   '  |  レビューコンパイラ: ' + result['compilerCommit'][:12] +
                   '  |  SOURCE: ' + result['sourceSha256'][:16] +
                   '  |  geometry: ' + result['geometrySha256'][:16])
        ttk.Label(panel, text=details, style='Muted.TLabel', wraplength=980).pack(anchor='w', pady=(0, 8))
        viewport = ttk.Frame(panel)
        viewport.pack(fill='both', expand=True)
        preview = NativeVoxelPreview(viewport)
        preview.pack(fill='both', expand=True)
        preview.show(result['reviewScene'])

        def close_review():
            try:
                preview.destroy()
            finally:
                popup.destroy()
        popup.protocol('WM_DELETE_WINDOW', close_review)
        # Keep explicit references until the reviewer closes the Toplevel.
        popup._v11_review_preview = preview
        popup._v11_review_result = result

    def import_external_v11_source(self):
        """Open an external B143 design as a NEW unapproved project proposal.

        No model inference, conversion, accepted history writes, or world I/O.
        The frozen SHA-checked B143 is the only geometry compiler.
        """
        if self.busy or (self.pending_revision is not None and
                not self._is_generic_new_draft(self.pending_revision)):
            return
        engine = self.manager.active_path
        if engine is None:
            messagebox.showwarning('固定B143未導入', '確認済みB143を導入してから読み込んでください。')
            return
        filename = filedialog.askopenfilename(
            title='B143 SOURCE または汎用生成の完了レシートを選ぶ（未承認）',
            filetypes=[('B143 SOURCE JSON', '*.json')])
        if not filename:
            return False
        if self.pending_revision is not None:
            if Path(filename).name != GENERIC_RECEIPT_NAME:
                messagebox.showwarning('未承認案を保護', '準備した汎用修正の完了レシートを選んでください。')
                return False
            return self._import_generic_draft_run(Path(filename).parent)
        if Path(filename).name == GENERIC_RECEIPT_NAME:
            return self._import_generic_run(Path(filename).parent)
        return self._import_v11_filename(filename)

    def _detail_edit_available(self):
        if (self.busy or self.edit_scope is None or self.manager.active_path is None
                or self.manager.active_sha != V11_ENGINE_SHA):
            return False
        if self.pending_revision is not None:
            return self._is_generic_new_draft(self.pending_revision)
        return self.design is not None and self.scene is not None and self.current_snapshot is not None

    def _refresh_detail_edit_button(self):
        if hasattr(self, 'detail_edit_btn'):
            self.detail_edit_btn.configure(state='normal' if self._detail_edit_available() else 'disabled')

    def show_detail_editor(self):
        """Exact manual edits to the current verified SOURCE; never send to AI."""
        if not self._detail_edit_available():
            return
        candidate = self.pending_revision
        base = candidate['design'] if candidate is not None else self.design
        scene = candidate['scene'] if candidate is not None else self.scene
        mode = '修正案（未承認）' if candidate is not None else '作品のみ'
        if self.view_mode.get() != mode or self.preview.scene is not scene:
            messagebox.showinfo('細部編集', '実際に編集する作品の通常3D表示で修正範囲を選択してください。', parent=self)
            return
        try:
            scope = normalize_edit_scope(copy.deepcopy(self.edit_scope))
            if not any(p[:3] == scope['selected'] for p in scene['primitives']):
                raise StudioError('選択セルが現在の作品にありません。もう一度3Dで選択してください')
            head = self.history.head()
            head_id = head['revisionId'] if head else None
            head_sha = head.get('snapshotSha256') if head else None
            engine, engine_sha = self.manager.active_path, self.manager.active_sha
            if candidate is not None:
                self._check_generic_draft_base(candidate, engine_sha)
            elif (head is None or self.current_snapshot['revisionId'] != head_id
                    or self.current_snapshot['snapshotSha256'] != head_sha
                    or base != head['design'] or scene['sourceSha256'] != head['sourceSha256']
                    or scene['geometrySha256'] != head['geometrySha256']):
                raise StudioError('編集元の表示と保存履歴が一致しません')
            original, original_scene = copy.deepcopy(base), copy.deepcopy(scene)
        except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror('細部編集', str(exc), parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title('細部編集 — AI推論なし')
        dialog.transient(self)
        dialog.grab_set()
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text=f'中心 {tuple(scope["selected"])} / 周囲 {scope["radius"]} ブロック').pack(anchor='w')
        ttk.Label(panel, text='キャンバス内の選択範囲だけを変更します。', wraplength=420).pack(anchor='w', pady=(2, 8))
        operation = tk.StringVar(master=dialog, value='paint')
        material = tk.StringVar(master=dialog, value=DETAIL_MATERIALS[0])
        for value, title in (
                ('paint', '材質変更（空洞はそのまま）'),
                ('carve', '切り抜き（選択範囲を削除）'),
                ('fill', '充填（空洞も既存セルも指定材質へ）')):
            ttk.Radiobutton(panel, text=title, variable=operation, value=value).pack(anchor='w', pady=2)
        ttk.Label(panel, text='材質（切り抜きでは使用しません）').pack(anchor='w', pady=(8, 2))
        ttk.Combobox(panel, textvariable=material, values=DETAIL_MATERIALS, state='readonly').pack(fill='x')
        ttk.Label(panel, text='未承認プレビューを作成します。保存・施工は行いません。',
                  wraplength=420).pack(anchor='w', pady=(8, 8))

        def unchanged():
            current = self.history.head()
            if (self.manager.active_path != engine or self.manager.active_sha != engine_sha
                    or self.pending_revision is not candidate or self.edit_scope != scope
                    or (current['revisionId'] if current else None) != head_id
                    or (current.get('snapshotSha256') if current else None) != head_sha):
                raise StudioError('編集元・範囲・エンジンまたは履歴が変わりました')
            current_design = candidate['design'] if candidate is not None else self.design
            current_scene = candidate['scene'] if candidate is not None else self.scene
            if (current_design != original or current_scene is None
                    or current_scene['sourceSha256'] != original_scene['sourceSha256']
                    or current_scene['geometrySha256'] != original_scene['geometrySha256']):
                raise StudioError('編集元SOURCEが変わりました')

        def apply():
            if not self._detail_edit_available():
                return
            try:
                unchanged()
                if self.view_mode.get() != mode or self.preview.scene is not scene:
                    raise StudioError('編集する3D表示が切り替わりました')
            except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
                messagebox.showerror('細部編集', str(exc), parent=dialog)
                return
            if not self._confirm_replace_failed_generation():
                return
            op = operation.get()
            selected_material = None if op == 'carve' else material.get()
            dialog.destroy()

            def work():
                return edit_detail(original, original_scene, scope, op, selected_material,
                                   lambda d: run_bridge(engine, d))

            def done(result):
                unchanged()
                revised, after, delta = result
                self.failed_generation = None
                if candidate is None:
                    self.pending_revision = dict(kind='revision', design=revised, scene=after,
                        delta=delta, parentId=head_id, expectedHead=head_id,
                        parentGeometrySha256=original_scene['geometrySha256'], engineSha=engine_sha,
                        provider='OFFLINE_DETAIL_EDIT', model='', savedDraftPaths=[], editScope=scope)
                else:
                    candidate['previousDraft'] = dict(design=original, scene=original_scene,
                        provider=candidate['provider'], model=candidate['model'],
                        editScope=copy.deepcopy(candidate.get('editScope')))
                    if 'genericReview' in candidate:
                        candidate['previousDraft']['genericReview'] = candidate.pop('genericReview')
                    candidate.update(design=revised, scene=after, delta=delta, editScope=scope,
                                     provider='OFFLINE_DETAIL_EDIT', model='')
                    candidate.pop('savedDraftSourceSha', None)
                self._generic_prepared_request = None
                self.edit_scope = copy.deepcopy(scope)
                self._update_edit_scope_label()
                self.view_mode.set('修正案（未承認）')
                self._refresh_view(preserve_camera=True)
                self._refresh_buttons()
                n = delta['counts']
                self.caption.set(f'細部編集案 | 追加{n["added"]} / 削除{n["removed"]} / 交換{n["replaced"]} | 未承認')
                self.status.set('全セルを固定B143で照合しました。範囲外の変更なし。AI推論・保存・施工なし。')

            self._start('細部編集を固定B143で検証中', work, done)

        buttons = ttk.Frame(panel)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='キャンセル', command=dialog.destroy).pack(side='right')
        ttk.Button(buttons, text='未承認プレビューを作成', command=apply).pack(side='right', padx=(0, 6))

    def compose_source(self):
        """Create an unapproved union of the displayed work and another SOURCE."""
        if self.busy or self.manager.active_sha != V11_ENGINE_SHA or self.manager.active_path is None:
            return
        draft = self.pending_revision
        if draft is not None and draft.get('kind') != 'new':
            return
        base = draft['design'] if draft is not None else self.design
        scene = draft['scene'] if draft is not None else self.scene
        if base is None or scene is None:
            return
        try:
            head = self.history.head()
            head_id = head['revisionId'] if head else None
            snapshot = head.get('snapshotSha256') if head else None
            if draft is not None:
                if draft.get('engineSha') != self.manager.active_sha or draft.get('expectedHead') != head_id:
                    raise StudioError('合成元の履歴またはB143が変わりました')
            elif (head is None or (self.current_snapshot or {}).get('revisionId') != head_id
                    or base != head['design'] or scene['sourceSha256'] != head['sourceSha256']
                    or scene['geometrySha256'] != head['geometrySha256']):
                raise StudioError('合成元の保存履歴と表示作品が一致しません')
            original = copy.deepcopy(base)
            original_scene = copy.deepcopy(scene)
        except (StudioError, OSError, ValueError, KeyError) as exc:
            messagebox.showerror('作品合成', str(exc), parent=self)
            return
        filename = filedialog.askopenfilename(title='追加するB143 SOURCEを選択',
            filetypes=[('B143 SOURCE JSON', '*.json')], parent=self)
        if not filename:
            return
        try:
            addition = read_external_b143_source(filename, allow_v11_shapes=True)
            # Suggested side-by-side placement. User can change all six values.
            a, b = original['bounds'], addition['bounds']
            dx = original_scene['bounds']['maxX'] + 2
            suggested = (min(128, max(a['width'], dx + b['width'])),
                         min(96, max(a['height'], b['height'])),
                         min(128, max(a['depth'], b['depth'])))
        except (StudioError, OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror('作品合成', str(exc), parent=self)
            return
        raw = simpledialog.askstring('作品合成の相対位置とXYZ上限',
            '追加SOURCEの相対移動 dx,dy,dz ; 合成後のX,Y,Z上限 ; 回転度,反転(0/1)\n'
            '例: 30,0,0;64,32,64;90,1\n回転は0/90/180/270。反転は回転後のX軸方向。\n'
            '回転・反転は追加作品のキャンバス全体に適用してから移動します。\n'
            '最大128,96,128・体積500000。元作品は切断・縮小しません。',
            initialvalue=f'{dx},0,0;' + ','.join(map(str, suggested)) + ';0,0', parent=self)
        if raw is None:
            return
        try:
            parts = raw.split(';')
            if len(parts) not in (2, 3):
                raise ValueError('expected offset;bounds;rotation,mirror')
            left, right = parts[:2]
            offset = tuple(int(v.strip()) for v in left.split(','))
            bounds = normalize_xyz(*right.split(','))
            rotation, flip = (map(int, parts[2].split(',')) if len(parts) == 3 else (0, 0))
            if rotation not in (0, 90, 180, 270) or flip not in (0, 1):
                raise ValueError('invalid transform')
        except (ValueError, TypeError):
            messagebox.showwarning('作品合成', '相対XYZと上限XYZを3整数ずつ、回転を0/90/180/270、反転を0/1で入力してください。', parent=self)
            return
        if not self._confirm_replace_failed_generation():
            return
        engine, engine_sha = self.manager.active_path, self.manager.active_sha
        def work():
            def compiler(design):
                return run_bridge(engine, design)
            checked = compiler(original)
            if (checked['sourceSha256'] != original_scene['sourceSha256'] or
                    checked['geometrySha256'] != original_scene['geometrySha256']):
                raise StudioError('合成元SOURCEを再現できません')
            result, combined = compose_sources(original, addition, offset, bounds, compiler,
                                               rotation=rotation, mirror=bool(flip))
            return result, combined, compare_scenes(checked, combined)

        def done(value):
            current = self.history.head()
            if (self.manager.active_sha != engine_sha or self.pending_revision is not draft
                    or (current['revisionId'] if current else None) != head_id
                    or (current.get('snapshotSha256') if current else None) != snapshot):
                raise StudioError('合成中に履歴または表示作品が変わりました')
            result, combined, delta = value
            if draft is None:
                self._hold_generated_candidate(result, combined, 'OFFLINE_COMPOSITION', '', head_id)
            else:
                if (draft['design'] != original or
                        draft['scene']['geometrySha256'] != original_scene['geometrySha256']):
                    raise StudioError('合成元が切り替わりました')
                draft['previousDraft'] = dict(design=original, scene=original_scene,
                    provider=draft['provider'], model=draft['model'],
                    editScope=copy.deepcopy(draft.get('editScope')))
                if 'genericReview' in draft:
                    draft['previousDraft']['genericReview'] = draft.pop('genericReview')
                draft.update(design=result, scene=combined, delta=delta, editScope=None,
                             provider='OFFLINE_COMPOSITION', model='')
                draft.pop('savedDraftSourceSha', None)
                self.edit_scope = None
                self._update_edit_scope_label()
            self._generic_prepared_request = None
            self.view_mode.set('修正案（未承認）')
            self._refresh_view()
            self._refresh_buttons()
            self.caption.set(f'複合作品 | {combined["stats"]["voxels"]:,}セル | 未承認・未施工')
            self.status.set('SOURCE合成完了。AI推論なし。元作品と保存履歴は未変更です。')
        self._start('2つのSOURCEを固定B143で合成・照合中', work, done)

    @staticmethod
    def _is_generic_new_draft(candidate):
        return (isinstance(candidate, dict) and candidate.get('kind') == 'new'
                and candidate.get('provider') in ('GENERIC_OWNED_REVIEW', 'OFFLINE_COMPOSITION', 'OFFLINE_DETAIL_EDIT'))

    def _check_generic_draft_base(self, candidate, engine_sha, prepared=None):
        if (not self._is_generic_new_draft(candidate) or self.pending_revision is not candidate
                or engine_sha != V11_ENGINE_SHA or self.manager.active_sha != engine_sha
                or self.manager.active_path is None or candidate.get('engineSha') != engine_sha):
            raise StudioError('未承認汎用案またはB143が変更されました')
        head = self.history.head()
        head_id = head['revisionId'] if head else None
        if candidate.get('expectedHead') != head_id:
            raise StudioError('承認済み履歴HEADが変わりました')
        if prepared is not None and (prepared.get('studioDraftRevision') is not True
                or prepared.get('mode') != 'revision' or prepared.get('studioParentId') != head_id
                or candidate['scene']['sourceSha256'] != prepared.get('previousSourceSha256')
                or prepared.get('studioExpectedHead') != head_id
                or prepared.get('studioExpectedHeadSnapshotSha256') !=
                    (head.get('snapshotSha256') if head else None)
                or candidate['scene']['geometrySha256'] != prepared.get('previousGeometrySha256')):
            raise StudioError('準備した修正要求と現在の未承認案が一致しません')

    def _check_generic_terrain_context(self, prepared):
        if 'studioTerrainAnchor' not in prepared:
            return
        if (self.terrain is None or self._coords() != tuple(prepared['studioTerrainAnchor'])
                or self.terrain.get('archiveSha256') != prepared.get('studioTerrainArchiveSha256')):
            raise StudioError('地形付き要求の位置または読取ワールドが変わりました。元の地形と位置に戻してください。')

    def _check_generic_scope(self, prepared):
        if prepared.get('mode') == 'revision':
            scope = self.edit_scope
            if prepared.get('studioDraftRevision') and scope is None:
                scope = (self.pending_revision or {}).get('editScope')
            assert_prepared_edit_scope(prepared, scope)

    def execute_approved_generic(self):
        """The explicit button action approves only the exact prepared request."""
        if self.busy or self._closed:
            return False
        current = getattr(self, '_generic_prepared_request', None)
        if not isinstance(current, dict):
            return False
        approved_request_sha = current.get('requestSha256')
        if (not isinstance(approved_request_sha, str) or len(approved_request_sha) != 64
                or any(c not in '0123456789abcdef' for c in approved_request_sha)
                or current.get('studioExecutionAttempted')):
            return False
        try:
            if (self.prompt.get('1.0', 'end').strip() != current.get('studioInputPrompt')
                    or self.model.get().strip() != current.get('studioInputModel')
                    or self.prompt_mode.get() != current.get('studioInputMode')
                    or bool(self.generic_terrain_enabled.get()) !=
                    bool(current.get('studioTerrainEnabled'))
                    or self.llm_provider.get() != 'Ollama'):
                raise StudioError('要求準備後に入力またはモデル選択が変わりました。再準備してください。')
            self._check_generic_terrain_context(current)
            engine, engine_sha = self.manager.active_path, self.manager.active_sha
            if engine is None or engine_sha != V11_ENGINE_SHA:
                raise StudioError('審査済みV11 B143が必要です')
            head = self.history.head()
            if ((head['revisionId'] if head else None) != current['studioExpectedHead'] or
                    (head.get('snapshotSha256') if head else None) !=
                    current['studioExpectedHeadSnapshotSha256']):
                raise StudioError('要求準備時から承認済み履歴が変わりました')
            mode = current['mode']
            if current.get('studioDraftRevision') is True:
                self._check_generic_draft_base(self.pending_revision, engine_sha, current)
                original = copy.deepcopy(self.pending_revision['design'])
            elif self.pending_revision is not None:
                raise StudioError('未承認案が表示されています')
            elif mode == 'revision':
                if (head is None or head.get('authoringMode') != GENERIC_AUTHORING_MODE
                        or (self.current_snapshot or {}).get('revisionId') != head['revisionId']
                        or current.get('studioParentId') != head['revisionId']
                        or self.design != head['design'] or self.scene is None
                        or self.scene['sourceSha256'] != current['previousSourceSha256']
                        or self.scene['geometrySha256'] != current['previousGeometrySha256']
                        or head['sourceSha256'] != current['previousSourceSha256']
                        or head['geometrySha256'] != current['previousGeometrySha256']):
                    raise StudioError('保存済み修正元が変わりました')
                original = copy.deepcopy(head['design'])
            elif mode == 'creation':
                original = None
            else:
                raise StudioError('不明な汎用要求の種類')
            self._check_generic_scope(current)
            out_dir = Path(current['outDir'])
            if out_dir.exists() or out_dir.is_symlink():
                raise StudioError('実行済みまたは使用中の要求です。再実行しません')
            prepared = copy.deepcopy(current)
            env = generic_studio_approval_environment(os.environ, current)
        except (StudioError, OSError, ValueError, KeyError, TypeError) as exc:
            self.status.set(str(exc))
            return False

        # Keep the one-request PRIVATE verifier input only in this child
        # environment. Never log it, persist it, or reuse an inherited value.
        current['studioExecutionAttempted'] = True
        prepared['studioExecutionAttempted'] = True

        def work():
            try:
                if original is not None:
                    checked = run_bridge(engine, original)
                    if (checked['sourceSha256'] != prepared['previousSourceSha256'] or
                            checked['geometrySha256'] != prepared['previousGeometrySha256']):
                        raise StudioError('修正元SOURCEを再現できません')
                return run_prepared_generic(node_exe=node_binary(), prepared=prepared,
                    prompt=prepared['studioPrompt'], approved_environ=env,
                    approved_request_sha=approved_request_sha)
            except Exception:
                # The owner may have started. Do not print PRIVATE exception
                # payloads or retry after an ambiguous transport failure.
                raise StudioError('汎用実行が完了しませんでした。既存ownerの診断を確認してください。自動再試行なし。') from None
            finally:
                env.clear()

        def done(value):
            receipt, directory = value
            if getattr(self, '_generic_prepared_request', None) != prepared:
                self.status.set('要求が切り替わりました。結果は自動受入しません。')
                return
            if directory is None or receipt.get('status') != 'SOURCE_READY_REVIEW_ONLY':
                self.status.set(generic_hold_message(receipt))
                return
            if Path(directory).resolve() != out_dir.resolve():
                raise StudioError('完了成果フォルダが要求と一致しません')
            # _poll clears busy before this callback; the existing importer
            # performs the full receipt, SOURCE, scope and history validation.
            self.accept_prepared_generic()

        # No UI cancellation/close once the owner starts; let its existing
        # monitor settle and release resources before accepting a result.
        self._start('承認済み汎用AIを1回実行中（owner完了待ち）', work, done)
        return True

    def accept_prepared_generic(self):
        """Import the current request's settled receipt; never launch inference."""
        if self.busy or self._closed:
            return False
        prepared = getattr(self, '_generic_prepared_request', None)
        if not prepared or self.manager.active_sha != V11_ENGINE_SHA or self.manager.active_path is None:
            return False
        draft = prepared.get('studioDraftRevision') is True
        if draft:
            if not self._is_generic_new_draft(self.pending_revision):
                return False
        elif self.pending_revision is not None:
            return False
        directory = Path(prepared['outDir'])
        # Missing receipt means no settled result is available. Do not scan
        # unrelated runs, infer success from SOURCE alone, or retry the owner.
        receipt = directory / GENERIC_RECEIPT_NAME
        if directory.is_symlink() or receipt.is_symlink():
            messagebox.showerror('汎用結果を保護', '成果フォルダまたはレシートがリンクです。')
            return False
        if not receipt.is_file():
            self.status.set('完了レシートがまだありません。承認・実行後に再度読み込んでください。推論は開始していません。')
            return False
        if draft:
            return self._import_generic_draft_run(directory)
        return self._import_generic_run(directory)

    def _import_generic_draft_run(self, directory):
        """Apply one settled external owned revision to the current NEW draft."""
        if self.busy:
            return False
        candidate = self.pending_revision
        prepared = copy.deepcopy(getattr(self, '_generic_prepared_request', None))
        engine, engine_sha = self.manager.active_path, self.manager.active_sha
        try:
            if not prepared or Path(prepared['outDir']).resolve() != Path(directory).resolve():
                raise StudioError('現在準備した汎用修正の完了レシートだけを読み込めます')
            self._check_generic_terrain_context(prepared)
            self._check_generic_draft_base(candidate, engine_sha, prepared)
            self._check_generic_scope(prepared)
            original = copy.deepcopy(candidate['design'])
            original_scene = copy.deepcopy(candidate['scene'])
            scope = normalize_edit_scope(copy.deepcopy(prepared.get('studioEditScope')))
        except (StudioError, OSError, ValueError, KeyError) as exc:
            messagebox.showerror('未承認案の保護', str(exc))
            return False

        def work():
            result = read_generic_run(directory,
                load_design=lambda p: read_external_b143_source(p, allow_v11_shapes=True),
                compile_design=lambda design: run_bridge(engine, design),
                expected_previous_design=original,
                expected_request_sha=prepared['requestSha256'],
                expected_model=prepared['model'], expected_head=prepared['headSha'],
                expected_prompt=prepared['studioPrompt'],
                bounds_limit=prepared['effectiveBoundsLimit'])
            if result['kind'] != 'revision':
                raise StudioError('修正要求に新規生成の結果を適用できません')
            before = result['previousScene']
            if (before['sourceSha256'] != original_scene['sourceSha256'] or
                    before['geometrySha256'] != original_scene['geometrySha256']):
                raise StudioError('未承認修正元の再現に失敗しました')
            result['delta'] = assert_changes_within_scope(before, result['scene'], scope)
            return result

        def done(result):
            self._check_generic_terrain_context(prepared)
            self._check_generic_draft_base(candidate, engine_sha, prepared)
            self._check_generic_scope(prepared)
            if (candidate['design'] != original or
                    getattr(self, '_generic_prepared_request', None) != prepared):
                raise StudioError('受入中に修正元または要求が変わりました')
            candidate['previousDraft'] = dict(design=original, scene=original_scene,
                provider=candidate['provider'], model=candidate['model'],
                editScope=copy.deepcopy(candidate.get('editScope')))
            if 'genericReview' in candidate:
                candidate['previousDraft']['genericReview'] = candidate.pop('genericReview')
            candidate.update(design=result['design'], scene=result['scene'],
                delta=result['delta'], editScope=scope, model=result['report']['model'],
                provider='GENERIC_OWNED_REVIEW')
            if 'genericReview' in result:
                candidate['genericReview'] = copy.deepcopy(result['genericReview'])
            candidate.pop('savedDraftSourceSha', None)
            self._generic_prepared_request = None
            self.edit_scope = copy.deepcopy(scope)
            self.edit_scope_radius.set(str(scope['radius']) if scope else '2')
            self._update_edit_scope_label()
            self.view_mode.set('修正案（未承認）')
            self._refresh_view(preserve_camera=True)
            self._refresh_buttons()
            counts = result['delta']['counts']
            self.caption.set(f'未承認汎用案を修正 | 追加{counts["added"]} / 削除{counts["removed"]} / 交換{counts["replaced"]}')
            self.status.set('修正前の案に戻せます。承認済み履歴とMinecraftは未変更です。')

        self._start('未承認汎用案の修正結果をB143で検証中', work, done)
        return True

    def _import_generic_run(self, directory):
        if self.busy or self.pending_revision is not None:
            return False
        engine = self.manager.active_path
        if engine is None:
            return False
        try:
            previous = self.history.head()
            expected_head_id = previous['revisionId'] if previous else None
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('履歴保護', str(exc))
            return False
        if not self._confirm_replace_failed_generation():
            return False
        engine_sha = self.manager.active_sha

        # When this run belongs to the current Studio preparation, bind the
        # imported receipt to that exact request. Older external review runs
        # remain importable as offline, independently unverified candidates.
        prepared = copy.deepcopy(getattr(self, '_generic_prepared_request', None))
        binding = {}
        if prepared and Path(prepared['outDir']).resolve() == Path(directory).resolve():
            try:
                self._check_generic_terrain_context(prepared)
                self._check_generic_scope(prepared)
            except (StudioError, OSError, ValueError, TypeError) as exc:
                messagebox.showwarning('準備済み要求の保護', str(exc))
                return False
            if prepared.get('studioDraftRevision'):
                messagebox.showwarning('未承認案の保護', '準備した未承認の修正元を開いてから読み込んでください。')
                return False
            if (prepared.get('studioExpectedHead') != expected_head_id or
                    prepared.get('studioExpectedHeadSnapshotSha256') !=
                    (previous.get('snapshotSha256') if previous else None)):
                messagebox.showwarning('履歴保護', '要求準備時から承認済み履歴が変わりました。')
                return False
            binding = dict(expected_request_sha=prepared['requestSha256'],
                           expected_model=prepared['model'],
                           expected_head=prepared['headSha'],
                           bounds_limit=prepared['effectiveBoundsLimit'])

        original = (copy.deepcopy(previous['design']) if previous and
                    previous.get('authoringMode') == GENERIC_AUTHORING_MODE and
                    (self.current_snapshot or {}).get('revisionId') == expected_head_id and
                    self.design == previous['design'] else None)
        scope = normalize_edit_scope(copy.deepcopy(self.edit_scope))
        if binding and prepared.get('mode') == 'revision':
            if original is None or prepared.get('studioParentId') != expected_head_id:
                messagebox.showwarning('修正元の変更', '準備した修正元の作品を開いてください。')
                return False
            scope = normalize_edit_scope(copy.deepcopy(prepared.get('studioEditScope')))
        if binding and 'studioPrompt' in prepared:
            binding['expected_prompt'] = prepared['studioPrompt']
        def work():
            result = read_generic_run(directory,
                load_design=lambda p: read_external_b143_source(p, allow_v11_shapes=engine_sha == V11_ENGINE_SHA),
                compile_design=lambda design: run_bridge(engine, design),
                expected_previous_design=original, **binding)
            if binding and (result['kind'] == 'revision') != (prepared.get('mode') == 'revision'):
                raise StudioError('準備要求と生成結果の種類が一致しません')
            if result['kind'] == 'revision':
                if (result['previousScene']['sourceSha256'] != previous['sourceSha256'] or
                        result['previousScene']['geometrySha256'] != previous['geometrySha256']):
                    raise StudioError('保存済み汎用作品の再現に失敗しました')
                result['delta'] = assert_changes_within_scope(result['previousScene'], result['scene'], scope)
            return result

        def done(result):
            if self.manager.active_sha != engine_sha:
                raise StudioError('B143が受入中に変わりました。汎用生成案は破棄しました')
            if binding:
                self._check_generic_terrain_context(prepared)
                self._check_generic_scope(prepared)
                current = self.history.head()
                if (getattr(self, '_generic_prepared_request', None) != prepared or
                        (current['revisionId'] if current else None) != prepared['studioExpectedHead'] or
                        (current.get('snapshotSha256') if current else None) !=
                        prepared['studioExpectedHeadSnapshotSha256']):
                    raise StudioError('受入中に要求または承認済み履歴が変わりました')
            if result['kind'] == 'revision':
                head = self.history.head()
                if (head is None or head['revisionId'] != expected_head_id or
                        (self.current_snapshot or {}).get('revisionId') != expected_head_id or
                        self.design != original or self.scene is None or
                        self.scene['geometrySha256'] != previous['geometrySha256']):
                    raise StudioError('修正元が変化したため、汎用修正案を破棄しました')
                self.failed_generation = None
                self.pending_revision = dict(kind='revision', design=result['design'],
                    scene=result['scene'], delta=result['delta'], parentId=expected_head_id,
                    expectedHead=expected_head_id, parentGeometrySha256=previous['geometrySha256'],
                    engineSha=engine_sha, provider='GENERIC_OWNED_REVIEW',
                    model=result['report']['model'], savedDraftPaths=[], editScope=scope)
                if 'genericReview' in result:
                    self.pending_revision['genericReview'] = copy.deepcopy(result['genericReview'])
                self.edit_scope = copy.deepcopy(scope)
                self.edit_scope_radius.set(str(scope['radius']) if scope else '2')
                self._update_edit_scope_label()
                if binding:
                    self._generic_prepared_request = None
                self.view_mode.set('修正案（未承認）')
                self._refresh_view()
                self._refresh_buttons()
                counts = result['delta']['counts']
                self.caption.set(f'汎用修正案 | 追加{counts["added"]} / 削除{counts["removed"]} / 交換{counts["replaced"]} | 未承認')
                self.status.set('修正元・SOURCE・差分を検証しました。承認前の履歴は未変更です。')
                return
            self._hold_generated_candidate(result['design'], result['scene'],
                'GENERIC_OWNED_REVIEW', result['report']['model'], expected_head_id)
            if 'genericReview' in result:
                self.pending_revision['genericReview'] = copy.deepcopy(result['genericReview'])
            if binding:
                self._generic_prepared_request = None
            self._refresh_buttons()
            self.caption.set('汎用生成結果 | B143合格 | 未承認・未保存')
            self.status.set('完了レシート・原回答・SOURCEを照合し3D表示しました。'
                            '未承認案を保存・修正準備できます。真正実行には個別承認が必要です。')
        self._start('汎用生成の完了成果を固定B143で再検証', work, done)
        return True

    def _import_v11_filename(self, filename, on_imported=None):
        if self.busy or self.pending_revision is not None:
            return False
        engine = self.manager.active_path
        if engine is None:
            return False
        try:
            previous = self.history.head()
            expected_head_id = previous['revisionId'] if previous else None
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('履歴保護', '保存履歴を確認できません: ' + str(exc))
            return
        if not self._confirm_replace_failed_generation():
            return
        engine_sha = self.manager.active_sha
        def work():
            design = read_external_b143_source(filename, allow_v11_shapes=engine_sha == V11_ENGINE_SHA)
            try:
                scene = run_bridge(engine, design)
            except StudioError as exc:
                if 'B143_' in str(exc):
                    raise StudioError('この外部SOURCEは固定B143で不合格です。'
                                      '自動変換せず元ファイルを維持しました: ' + str(exc)) from exc
                raise
            return design, scene
        def done(result):
            if self.manager.active_sha != engine_sha:
                raise StudioError('B143が読み込み中に変わりました。外部案は破棄しました')
            design, scene = result
            self._hold_generated_candidate(design, scene, 'V11_EXTERNAL_SOURCE', '', expected_head_id)
            self.caption.set('外部B143 SOURCE：' + str(design['title'])[:100]
                             + ' | 未承認・未保存。3Dで確認後に承認・破棄してください')
            self.status.set('外部SOURCEを固定B143で検証しました。元ファイル・保存履歴・Minecraftは未変更です。')
            if on_imported is not None:
                on_imported()
        self._start('外部V11 SOURCEを固定B143で読み込み・3D検証中', work, done)
        return True

    @staticmethod
    def _compile_new_model_draft(engine, design):
        """Frozen B143 remains authority; only an out-of-bounds canvas may grow.

        Never change the generated elements, fabricate geometry, or circumvent a
        SOURCE refusal. A second *compiler* check is not a second LLM request.
        """
        try:
            return design, run_bridge(engine, design), ''
        except StudioError as error:
            if 'B143_OUTSIDE_LOCAL_BOUNDS' not in str(error):
                raise
            expanded = expand_generated_canvas_bounds(design)
            if expanded is None:
                raise
            candidate, report = expanded
            try:
                scene = run_bridge(engine, candidate)
            except StudioError as retry_error:
                if 'B143_' not in str(retry_error):
                    raise  # Never mask a changed engine or safety failure.
                raise error from retry_error
            dimensions = ', '.join(
                f'{axis} {change["before"]}→{change["after"]}'
                for axis, change in report['changes'].items())
            note = ('SOURCEの建築範囲のみ自動補正（' + dimensions +
                    '）。要素を変えず固定B143で再検証済み。')
            return candidate, scene, note

    def prepare_generic_design(self, *, revision=False, draft=False):
        if self.busy or (self.pending_revision is not None and not draft):
            return
        draft_base = self.pending_revision if draft else None
        if draft and (not revision or not self._is_generic_new_draft(draft_base)):
            return
        if self.manager.active_path is None or self.manager.active_sha != V11_ENGINE_SHA:
            messagebox.showwarning('汎用造形に必要なB143',
                '汎用生成には繰り返し・階段形状に対応した審査済みV11 B143が必要です。'
                '旧版を保持している場合は、保存済み作品・未承認案を確認してからStudioを再起動してください。'
                'モデルには送信していません。')
            return
        prompt = self.prompt.get('1.0', 'end').strip()
        visible_prompt = prompt
        model = self.model.get().strip()
        visible_model = model
        visible_mode = self.prompt_mode.get()
        if self.llm_provider.get() != 'Ollama' or model != V11_STUDIO_MODEL:
            messagebox.showwarning('汎用モデル', '現在の汎用実行候補はOllamaのqwen3:14bに対応しています。')
            return
        try:
            prompt = format_generic_brief(prompt, revision=revision)
        except ValueError as exc:
            messagebox.showwarning('入力内容', str(exc), parent=self)
            return
        previous = None
        scope = None
        engine = self.manager.active_path
        engine_sha = self.manager.active_sha
        initial = getattr(self, '_last_generic_xyz', '128,96,128')
        try:
            saved_head = self.history.head()
            expected_head = saved_head['revisionId'] if saved_head else None
            expected_snapshot = saved_head.get('snapshotSha256') if saved_head else None
        except (StudioError, OSError, ValueError, KeyError) as exc:
            messagebox.showerror('履歴保護', str(exc))
            return
        if draft:
            try:
                self._check_generic_draft_base(draft_base, engine_sha)
                previous = dict(design=copy.deepcopy(draft_base['design']),
                    expectedHead=draft_base['expectedHead'],
                    editScope=copy.deepcopy(draft_base.get('editScope')),
                    sourceSha256=draft_base['scene']['sourceSha256'],
                    geometrySha256=draft_base['scene']['geometrySha256'])
                scope = normalize_edit_scope(copy.deepcopy(self.edit_scope or previous.get('editScope')))
                prompt = self._scope_revision_instruction(prompt, scope)
                dims = previous['design']['bounds']
                initial = ','.join(str(dims[k]) for k in ('width', 'height', 'depth'))
            except (StudioError, OSError, ValueError, KeyError) as exc:
                messagebox.showerror('汎用修正元', str(exc))
                return
        elif revision:
            try:
                previous = saved_head
                if (engine is None or previous is None or
                        previous.get('authoringMode') != GENERIC_AUTHORING_MODE or
                        (self.current_snapshot or {}).get('revisionId') != previous['revisionId'] or
                        self.design != previous['design'] or self.scene is None or
                        self.scene['sourceSha256'] != previous['sourceSha256'] or
                        self.scene['geometrySha256'] != previous['geometrySha256']):
                    raise StudioError('修正元の保存履歴と表示中の作品が一致しません。')
                previous = copy.deepcopy(previous)
                scope = normalize_edit_scope(copy.deepcopy(self.edit_scope))
                prompt = self._scope_revision_instruction(prompt, scope)
                dims = previous['design']['bounds']
                initial = ','.join(str(dims[k]) for k in ('width', 'height', 'depth'))
            except (StudioError, OSError, ValueError, KeyError) as exc:
                messagebox.showerror('汎用修正元', str(exc))
                return
        text = simpledialog.askstring('XYZ上限',
            'X（幅）, Y（高さ）, Z（奥行）の上限を入力してください。\n現在の実装上限: 128, 96, 128（超える指定は実効上限に制限）\n総体積500,000・実セル160,000以内。上限は作品の確定サイズではありません。',
            initialvalue=initial, parent=self)
        if text is None:
            return
        try:
            bounds = normalize_xyz(*text.split(','))
        except (TypeError, ValueError):
            messagebox.showwarning('XYZ入力', '8〜9007199254740991の整数を3つ入力してください。')
            return
        terrain_metadata = {}
        if self.generic_terrain_enabled.get():
            try:
                if self.terrain is None:
                    raise StudioError('先に.mcworldの地形を読み取ってください。')
                anchor = self._coords()
                prompt = add_terrain_context(prompt, self.terrain, anchor)
                terrain_metadata = dict(studioTerrainAnchor=list(anchor),
                    studioTerrainArchiveSha256=self.terrain.get('archiveSha256'))
            except (StudioError, OSError, ValueError, TypeError) as exc:
                messagebox.showwarning('地形付き汎用生成', str(exc), parent=self)
                return
        try:
            validate_generic_brief(prompt)
        except ValueError as exc:
            messagebox.showwarning('入力内容', str(exc), parent=self)
            return
        if not revision:
            self._last_generic_xyz = ','.join(str(bounds[k]) for k in ('width', 'height', 'depth'))
        def work():
            options = {}
            if previous is not None:
                checked = run_bridge(engine, previous['design'])
                if (checked['sourceSha256'] != previous['sourceSha256'] or
                        checked['geometrySha256'] != previous['geometrySha256']):
                    raise StudioError('修正元のB143再検証に失敗しました')
                options = dict(previous_design=previous['design'], previous_identity=dict(
                    previousSourceSha256=checked['sourceSha256'],
                    previousGeometrySha256=checked['geometrySha256']))
            return prepare_generic(node_exe=node_binary(), prompt=prompt,
                                   model=model, bounds=bounds, **options)
        def done(prepared):
            if self.manager.active_sha != engine_sha or self.manager.active_path is None:
                raise StudioError('準備中にB143が変わりました。実行しないでください。')
            if (self.prompt.get('1.0', 'end').strip() != visible_prompt
                    or self.model.get().strip() != visible_model
                    or self.prompt_mode.get() != visible_mode):
                raise StudioError('準備中に入力またはモデル選択が変わりました。再準備してください。')
            current_head = self.history.head()
            if ((current_head['revisionId'] if current_head else None) != expected_head or
                    (current_head.get('snapshotSha256') if current_head else None) != expected_snapshot):
                raise StudioError('準備中に承認済み履歴が変わりました。実行しないでください。')
            prepared.update(terrain_metadata)
            prepared['studioInputPrompt'] = visible_prompt
            prepared['studioInputModel'] = visible_model
            prepared['studioInputMode'] = visible_mode
            prepared['studioTerrainEnabled'] = bool(terrain_metadata)
            self._check_generic_terrain_context(prepared)
            prepared['studioExpectedHead'] = expected_head
            prepared['studioExpectedHeadSnapshotSha256'] = expected_snapshot
            if draft:
                if self.pending_revision is not draft_base:
                    raise StudioError('準備中に未承認案が切り替わりました')
                self._check_generic_draft_base(draft_base, engine_sha)
                if (draft_base['design'] != previous['design'] or
                        draft_base['scene']['sourceSha256'] != previous['sourceSha256'] or
                        draft_base['scene']['geometrySha256'] != previous['geometrySha256']):
                    raise StudioError('準備中に未承認案が変わりました')
                prepared['studioDraftRevision'] = True
                prepared['studioParentId'] = previous['expectedHead']
                prepared['studioEditScope'] = scope
            elif previous is not None:
                head = self.history.head()
                if (head is None or
                        head['revisionId'] != previous['revisionId'] or
                        (self.current_snapshot or {}).get('revisionId') != previous['revisionId']):
                    raise StudioError('準備中に修正元が変わりました。実行しないでください。')
                prepared['studioParentId'] = previous['revisionId']
                prepared['studioEditScope'] = scope
            prepared['studioPrompt'] = prompt
            self._check_generic_scope(prepared)
            self._generic_prepared_request = prepared
            self._refresh_buttons()
            cap = prepared['effectiveBoundsLimit']
            terrain_note = ' / 読取地形付き' if terrain_metadata else ''
            self.status.set(f'汎用要求準備完了（POST 0）: XYZ {cap["width"]}, {cap["height"]}, {cap["depth"]}{terrain_note}。専用ボタンでこの要求を1回だけ承認・実行できます。')
            messagebox.showinfo('汎用要求を準備しました',
                'モデルへの送信はしていません。\n準備済み要求を実行する場合は「準備済み要求を承認して1回実行」を押してください。'
                'その操作がこの要求1件の承認となり、自動再試行はありません。\n\n'
                '成果予定フォルダ: ' + prepared['outDir'] + '\n'
                '要求SHA: ' + prepared['requestSha256'] +
                ('\n修正元SOURCE: ' + prepared['studioPreviousSourcePath'] if revision else ''), parent=self)
        # Starting a replacement retires the old prepared request even if
        # the new preparation fails. Its on-disk results are not deleted.
        self._generic_prepared_request = None
        self._start('汎用要求を準備中（推論なし）', work, done)

    def generate(self):
        """Explicit legacy architecture action, not the default generic route."""
        if self.busy:
            return
        if self.pending_revision is not None:
            messagebox.showwarning('未承認の修正案', '先に修正案を承認または却下してください。')
            return
        if self.prompt_mode.get() != 'new':
            messagebox.showinfo('新規設計', '建築専用の新規設計は「新しい作品」を選んでください。修正は修正ボタンを使ってください。')
            return
        prompt = self.prompt.get('1.0', 'end').strip()
        provider = self.llm_provider.get()
        model = self.model.get().strip()
        if not self.manager.active_path:
            messagebox.showwarning('未導入', 'MAB B143エンジンを導入してください。')
            return
        if not prompt or not model:
            messagebox.showwarning('入力不足', '日本語指示とローカルLLMモデルを選んでください。')
            return
        if provider != 'Ollama' or model != V11_STUDIO_MODEL:
            messagebox.showwarning('V11新規生成のモデル設定',
                '建築専用の新規設計はV11の承認・監視付き入口を使います。'
                'Ollama / qwen3:14b を選択してください。')
            return
        self._generate_v11_studio_new(prompt, model)

    def _generate_v11_studio_new(self, prompt, model):
        """Route every Studio new-building action through the pinned V11 owner.

        There is deliberately no fallback to ask_llm/direct Ollama here.
        Revision remains a separate, later integration path.
        """
        engine = self.manager.active_path
        if not engine:
            messagebox.showwarning('未導入', '固定B143エンジンを導入してください。')
            return
        try:
            previous = self.history.head()
            expected_head_id = previous['revisionId'] if previous else None
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('建築履歴の保護',
                '現在の保存履歴を確認できないため生成を開始しません: ' + str(exc))
            return
        if not self._confirm_replace_failed_generation():
            return
        engine_sha = self.manager.active_sha
        cancel_event = threading.Event()

        def work():
            receipt, run_dir = run_v11_studio_generation(
                node_exe=node_binary(), prompt=prompt, model=model,
                bounded=True,
                cancel_event=cancel_event,
                on_execution_start=lambda: self._wait_for_v11_dispatch(cancel_event))
            result = read_v11_run(
                run_dir, load_design=lambda p: read_external_b143_source(p, allow_v11_shapes=engine_sha == V11_ENGINE_SHA),
                compile_design=lambda design: run_bridge(engine, design),
                expected_prompt=prompt, expected_model=model)
            report = result['report']
            if (report.get('requestSha256') != receipt.get('briefSha256') or
                    report.get('sourceSha256') != receipt.get('sourceSha256') or
                    report.get('geometrySha256') != receipt.get('geometrySha256')):
                raise V11GenerationError('V11_RECEIPT_SOURCE_SHA_MISMATCH')
            return receipt, run_dir, result

        def done(value):
            if self.manager.active_sha != engine_sha:
                raise StudioError('固定B143が受入中に変わりました。V11候補を破棄しました')
            receipt, run_dir, result = value
            self._hold_generated_candidate(
                result['design'], result['scene'], 'V11_R125_STUDIO', model,
                expected_head_id)
            self.pending_revision['v11Run'] = {
                'directory': str(run_dir),
                'reportSha256': result['reportSha256'],
                'receiptSha256': __import__('hashlib').sha256(
                    json.dumps(receipt, ensure_ascii=False, sort_keys=True,
                               separators=(',', ':')).encode('utf-8')).hexdigest(),
                'requestSha256': result['report']['requestSha256'],
                'originalSha256': result['report']['originalSha256'],
                'sourceSha256': result['report']['sourceSha256'],
                'geometrySha256': result['report']['geometrySha256'],
                'provenance': result['provenance'],
            }
            self.caption.set('V11 R125新規生成 | 固定B143合格 | 未承認・未保存。')
            self.status.set('V11の完了receipt、原回答、SOURCEを照合し、固定B143で再検証しました。'
                            '候補は3D表示中です。保存・ART採用・施工は行っていません。')

        self._start('V11承認・監視付き新規生成、receipt照合、固定B143再検証中',
                    work, done, cancel_event=cancel_event)

    def _wait_for_v11_dispatch(self, cancel_event):
        """Disable cancellation before handing the request to the owned runner."""
        acknowledged = threading.Event()
        self.pending_events.put(('dispatch', 'V11 owned run', None, None, True,
                                 cancel_event, acknowledged))
        if not acknowledged.wait(timeout=10):
            raise V11GenerationError('STUDIO_DISPATCH_UI_ACK_TIMEOUT')

    def _hold_generated_candidate(self, design, scene, provider, model, expected_head_id,
                                  source_note=''):
        """Present B143-verified new design without silently persisting it.

        Initial buildings and repairs share this explicit approval step.
        The currently approved building, output files and history stay intact.
        """
        head = self.history.head()
        if (head['revisionId'] if head else None) != expected_head_id:
            raise StudioError('建築履歴を保護: 別の操作で保存履歴が変わりました。AI生成案は採用しません')
        self.failed_generation = None
        self.edit_scope = None
        self._update_edit_scope_label()
        self.pending_revision = {
            'kind': 'new', 'design': design, 'scene': scene, 'delta': None,
            'engineSha': self.manager.active_sha, 'expectedHead': expected_head_id,
            'provider': provider, 'model': model, 'savedDraftPaths': [],
        }
        self.view_mode.set('修正案（未承認）')
        # This is a different building: fit its bounds rather than inheriting
        # an unrelated old building's tiny/offscreen camera scale.
        self._refresh_view()
        self._refresh_buttons()
        self.caption.set(f'{scene.get("title", "新しい作品")} | '
                         f'{scene["stats"]["voxels"]:,}セル | B143 SOURCE合格 | '
                         '未承認・未保存。3Dと動線を確認し、修正または承認・破棄してください。')
        self.status.set('AI生成案を3Dに表示しました。承認するまで保存履歴とSOURCE出力は変更されません。'
                        + (' ' + source_note if source_note else ''))

    def _hold_failed_generation(self, design, error, prompt, provider, model, expected_head_id):
        """Retain ONLY an invalid AI proposal for one user-triggered repair."""
        self.failed_generation = {
            'design': design, 'error': error, 'prompt': prompt,
            'provider': provider, 'model': model,
            'engineSha': self.manager.active_sha,
            'expectedHead': expected_head_id,
        }
        self._refresh_buttons()
        # No scene/history/latest-output changes; avoid false SOURCE PASS.
        self.caption.set('AI案はB143検証で不合格です（保存・施工していません）。'
                         '同じ案を修正するには左の「検証不合格のAI案を修正」を押してください。')
        self.status.set('SOURCE不合格（自動再推論なし）: ' + str(error)[:300])

    def repair_failed_generation(self):
        """Explicit one-request repair of a SOURCE-rejected *new* design."""
        candidate = self.failed_generation
        if self.busy or self.pending_revision is not None or candidate is None:
            return
        engine = self.manager.active_path
        if engine is None or self.manager.active_sha != candidate['engineSha']:
            messagebox.showerror('修正案を保護', 'B143エンジンが変わりました。古い不合格案は修正できません。')
            self.failed_generation = None
            self._refresh_buttons()
            return
        try:
            head = self.history.head()
            if (head['revisionId'] if head else None) != candidate['expectedHead']:
                raise StudioError('ほかの操作で保存履歴が更新されました。古い不合格案を破棄します。')
        except (StudioError, OSError, ValueError) as exc:
            self.failed_generation = None
            self._refresh_buttons()
            messagebox.showerror('修正案を保護', str(exc))
            return
        provider, model = candidate['provider'], candidate['model']
        cancel_event = threading.Event()
        def work():
            status = verify_loaded_model(provider, model)
            repaired = ask_llm(
                provider, status['inferenceModel'], candidate['prompt'],
                error=candidate['error'], previous_design=candidate['design'],
                on_progress=lambda message: self.pending_events.put(
                    ('progress', 'LOCAL_LLM', message, None, True, cancel_event)),
                cancel_event=cancel_event)
            if cancel_event.is_set():
                raise ModelCancelled('修正をキャンセルしました。回答は破棄しました。')
            try:
                repaired, scene, note = self._compile_new_model_draft(engine, repaired)
            except StudioError as exc:
                if 'B143_' not in str(exc):
                    raise
                return 'invalid', repaired, str(exc), ''
            return 'valid', repaired, scene, note
        def done(res):
            state, design, result, note = res
            if state == 'invalid':
                # Still invalid: one click performed exactly one inference.
                # Offer another EXPLICIT click without hidden retries.
                self._hold_failed_generation(design, result, candidate['prompt'],
                                             provider, model, candidate['expectedHead'])
            else:
                self._hold_generated_candidate(design, result, provider, model,
                                               candidate['expectedHead'], source_note=note)
        self._start('不合格AI案を1回だけ修正しB143検証中（自動再試行なし）',
                    work, done, cancel_event=cancel_event)

    def show_sample(self):
        if self.pending_revision is not None:
            return
        engine = self.manager.active_path
        if not engine:
            messagebox.showwarning('未導入','先にMABエンジンを導入してください。')
            return
        doc = example_library()
        try:
            existing = self.history.head()
            expected_head_id = existing['revisionId'] if existing else None
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('建築履歴の保護', '現在の保存履歴を確認できないためサンプルを開けません: '+str(exc))
            return
        if not self._confirm_replace_failed_generation():
            return
        def done(scene):
            # 'サンプルを見る' is preview, not consent to save a new project.
            # Reuse the exact B143-verified review/approve flow used by AI
            # generation; never mutate approved history merely by looking.
            self._hold_generated_candidate(doc, scene, 'OFFLINE_SAMPLE', '', expected_head_id)
            self.caption.set('AIなしのサンプル | B143 SOURCE合格 | 未承認・未保存。'
                             '3Dで確認後、必要な場合だけ承認・保存してください。')
        self._start('本物のMABでサンプル設計をSOURCE検証中（未承認プレビュー）',
                    lambda: run_bridge(engine, doc), done)

    def _sync_preview_outputs(self, design, scene, provider='SAVED_SOURCE', model=''):
        """Keep legacy preview exports aligned with the ACTIVE approved view.

        Never exports a draft, a Minecraft operation or an unverified world state.
        These preview files are not a construction journal/authorization.
        """
        out_dir = self.manager.root/'outputs'
        atomic_json(out_dir/'latest-design.json', design)
        atomic_json(out_dir/'latest-scene.json', scene)
        atomic_json(out_dir/'latest-receipt.json', {
            'appVersion':'0.3.0','createdAt':datetime.now(timezone.utc).isoformat(),
            'engineCommit':self.manager.active_sha,'sourceSha256':scene['sourceSha256'],
            'geometrySha256':scene['geometrySha256'],'provider':provider,'model':model,
            'readiness':'NOT_PREPARED','worldWrites':0})

    def _display_design(self, design, scene, provider, model, qualifier, *,
                        operation='new', expected_head_id=...):
        if operation == 'revision':
            previous = self.current_snapshot
            if previous is None:
                raise StudioError('修正元の設計履歴がありません')
            delta = compare_scenes(previous['scene'], scene)
            snapshot = self.history.commit(design, scene, engine_commit=self.manager.active_sha,
                                           operation='revision', previous_id=previous['revisionId'])
        else:
            delta = None
            commit_options = ({'expected_head_id': expected_head_id}
                              if expected_head_id is not ... else {})
            if provider in ('GENERIC_OWNED_REVIEW', 'OFFLINE_COMPOSITION', 'OFFLINE_DETAIL_EDIT'):
                commit_options['authoring_mode'] = GENERIC_AUTHORING_MODE
            snapshot = self.history.commit(design, scene, engine_commit=self.manager.active_sha,
                                           operation='new', **commit_options)
        self.current_snapshot = snapshot
        self.failed_generation = None
        self.edit_scope = None
        self.delta = delta
        self.scene = scene
        self.design = design
        self._sync_preview_outputs(design, scene, provider, model)
        self._update_edit_scope_label()
        self._refresh_view()
        self._refresh_buttons()
        self.caption.set(f'{scene.get("title", "作品")} | {scene["stats"]["voxels"]:,}セル'
                         f' | SOURCE検証成功 | {qualifier} | ' +
                         ('Education施工機能有効' if FORMAL_ART_ADOPTION_VERIFIED else '正式ART採用前は施工不可'))
        self.export_btn.configure(state='normal')
        if self.delta is not None:
            self.caption.set(self.caption.get() + ' | 追加' + str(self.delta['counts']['added']) +
                             ' / 削除' + str(self.delta['counts']['removed']) +
                             ' / 交換' + str(self.delta['counts']['replaced']) + '（施工前）')

    def _generic_saved_revision_unavailable(self):
        if (self.current_snapshot or {}).get('authoringMode') != GENERIC_AUTHORING_MODE:
            return False
        self.prepare_generic_design(revision=True)
        return True

    def revise_design(self):
        if self.pending_revision is not None:
            if self.pending_revision.get('kind') == 'new':
                self._revise_unapproved_generation()
            return
        if not self.scene or not self.design or self.current_snapshot is None:
            messagebox.showwarning('修正元なし','まず作品を作成してください。')
            return
        if self._generic_saved_revision_unavailable():
            return
        instruction = self.prompt.get('1.0','end').strip()
        model = self.model.get().strip()
        provider = self.llm_provider.get()
        engine = self.manager.active_path
        if not instruction or not model or engine is None:
            messagebox.showwarning('入力不足','修正内容を入力し、ローカルAIを選択してください。')
            return
        self._remember_model_choice()
        # Snapshot Tk state on the UI thread, never read Tk variables from
        # the inference worker (which can otherwise fail before the POST).
        revision_mode = 'delta' if self.fast_revision_mode.get() else 'full'
        edit_scope = normalize_edit_scope(copy.deepcopy(self.edit_scope))
        scoped_instruction = self._scope_revision_instruction(instruction, edit_scope)
        cancel_event = threading.Event()
        original = self.design
        pinned_hash = self.scene['geometrySha256']
        def work():
            # Read-only loaded-model gate, followed by exactly ONE inference.
            model_status = verify_loaded_model(provider, model)
            inference_model = model_status['inferenceModel']
            check = run_bridge(engine, original)
            if check['geometrySha256'] != pinned_hash:
                raise StudioError('現在のエンジンは元の設計を再現できません。変更を中止しました')
            ai_started = time.monotonic()
            draft = ask_llm(provider, inference_model, scoped_instruction, revision_base=original,
                            revision_mode=revision_mode,
                            on_progress=lambda message: self.pending_events.put(
                                ('progress', 'LOCAL_LLM', message, None, True, cancel_event)),
                            cancel_event=cancel_event)
            ai_seconds = time.monotonic() - ai_started
            if cancel_event.is_set():
                raise ModelCancelled('修正生成をキャンセルしました。回答を破棄しました。')
            self.pending_events.put(('progress', 'LOCAL_LLM',
                f'AIの応答完了（{ai_seconds:.1f}秒）。B143のSOURCEを検証中…',
                None, True, cancel_event))
            try:
                scene = run_bridge(engine, draft)
            except StudioError as exc:
                raise StudioError(f'{exc}\n（AI応答{ai_seconds:.1f}秒後のSOURCE検証で不合格。'
                                  '自動で再推論しません）') from exc
            delta = assert_changes_within_scope(check, scene, edit_scope)
            return draft, scene, delta
        def done(data):
            revised, scene, delta = data
            # The model response is only a DRAFT. No commit before approval.
            if self.current_snapshot is None or self.scene is None:
                raise StudioError('修正元が消えたため修正案を破棄しました')
            self.pending_revision = {
                'kind': 'revision', 'design': revised, 'scene': scene, 'delta': delta,
                'parentId': self.current_snapshot['revisionId'],
                'expectedHead': self.current_snapshot['revisionId'],
                'parentGeometrySha256': self.scene['geometrySha256'],
                'engineSha': self.manager.active_sha,
                'provider': provider, 'model': model, 'savedDraftPaths': [],
                'editScope': edit_scope,
            }
            self.edit_scope = copy.deepcopy(edit_scope)
            # Review the *finished candidate building* first. A colored delta
            # alone does not show usable rooms, shape or architectural quality.
            # Users can still choose '変更差分' from the existing view selector.
            self.view_mode.set('修正案（未承認）')
            self._refresh_view()
            counts = delta['counts']
            changes = describe_design_changes(original, revised)
            # Architectural fitness is still a human 3D review decision.
            # Do not confuse changed design declarations with valid entrances,
            # stairs, or attractive geometry (B143 only verifies SOURCE).
            geometry_note = ('3Dセルの変化なし' if not any(counts[k] for k in
                             ('added', 'removed', 'replaced')) else
                             f'セル追加{counts["added"]} / 削除{counts["removed"]} / 交換{counts["replaced"]}')
            self.caption.set(f'修正内容：{changes} | {geometry_note} | '
                             '3Dと動線を確認して承認・却下（未施工）')
            self.status.set('修正案の検証に成功しました。承認前の設計履歴は未変更です。')
        self._start('AI修正案の検証＋差分計算（ワールドには未反映）',work,done,
                    cancel_event=cancel_event)

    @staticmethod
    def _scope_revision_instruction(instruction, scope):
        if scope is None:
            return instruction
        low, high = scope['min'], scope['max']
        return (instruction + '\n\n【3D選択範囲の制約】'
                f'選択セルは {scope["selected"]}。変更可能範囲は '
                f'X={low[0]}..{high[0]}, Y={low[1]}..{high[1]}, '
                f'Z={low[2]}..{high[2]} のみ。範囲外の形・材質・セルを完全に保持し、'
                '指定範囲の中だけで修正してください。範囲外セルに変化があれば'
                'Studioが修正案を自動HOLDします。')

    def _revise_unapproved_generation(self):
        """Allow improving a *new* B143-pass draft before first approval.

        It uses the existing AI revision schema/engine; does not create a
        second geometry engine or a premature saved revision.
        """
        candidate = self.pending_revision
        if self.busy or candidate is None or candidate.get('kind') != 'new':
            return
        if self._is_generic_new_draft(candidate):
            self.prepare_generic_design(revision=True, draft=True)
            return
        engine = self.manager.active_path
        instruction = self.prompt.get('1.0', 'end').strip()
        provider, model = self.llm_provider.get(), self.model.get().strip()
        if not instruction or not model or engine is None:
            messagebox.showwarning('入力不足', '生成案への修正内容とローカルAIモデルを選択してください。')
            return
        if candidate['engineSha'] != self.manager.active_sha:
            messagebox.showerror('生成案の保護', 'B143エンジンが変更されました。生成案は修正できません。')
            return
        try:
            head = self.history.head()
            if (head['revisionId'] if head else None) != candidate['expectedHead']:
                raise StudioError('保存履歴が別の操作で変更されました。生成案を修正できません')
        except (StudioError, OSError, ValueError) as exc:
            messagebox.showerror('生成案の保護', str(exc))
            return
        revision_mode = 'delta' if self.fast_revision_mode.get() else 'full'
        edit_scope = normalize_edit_scope(copy.deepcopy(self.edit_scope or candidate.get('editScope')))
        scoped_instruction = self._scope_revision_instruction(instruction, edit_scope)
        original, original_scene = candidate['design'], candidate['scene']
        cancel_event = threading.Event()
        def work():
            status = verify_loaded_model(provider, model)
            # Revalidate the draft that is actually visible in 3D, not a
            # separately loaded approved project or the stale latest output.
            checked = run_bridge(engine, original)
            if (checked['geometrySha256'] != original_scene['geometrySha256']
                    or checked['sourceSha256'] != original_scene['sourceSha256']):
                raise StudioError('未承認の生成案を同じB143で再現できません')
            revised = ask_llm(
                provider, status['inferenceModel'], scoped_instruction,
                revision_base=original, revision_mode=revision_mode,
                on_progress=lambda msg: self.pending_events.put(
                    ('progress', 'LOCAL_LLM', msg, None, True, cancel_event)),
                cancel_event=cancel_event)
            if cancel_event.is_set():
                raise ModelCancelled('生成案の修正をキャンセルしました。回答は破棄しました。')
            # As with the first proposal, a bounds-only compiler rejection
            # may be repaired without another expensive model request.
            # This is limited to a still-unapproved NEW building; approved
            # revision and external V11 SOURCE paths retain their own rules.
            revised, scene, source_note = self._compile_new_model_draft(engine, revised)
            delta = assert_changes_within_scope(original_scene, scene, edit_scope)
            return revised, scene, source_note, delta
        def done(res):
            revised, scene, source_note, delta = res
            if self.pending_revision is not candidate:
                raise StudioError('生成案が切り替わりました。古いAI応答は破棄しました')
            # Keep exactly ONE earlier unapproved candidate, not a saved
            # revision or an unlimited hidden history. Revert a disappointing
            # AI iteration without repeating expensive inference.
            candidate['previousDraft'] = {
                'design': copy.deepcopy(original),
                'scene': copy.deepcopy(original_scene),
                'provider': candidate['provider'],
                'model': candidate['model'],
                'editScope': copy.deepcopy(candidate.get('editScope')),
            }
            if 'genericReview' in candidate:
                candidate['previousDraft']['genericReview'] = candidate.pop('genericReview')
            candidate['design'] = revised
            candidate['scene'] = scene
            candidate['delta'] = delta
            candidate['editScope'] = edit_scope
            self.edit_scope = copy.deepcopy(edit_scope)
            candidate['provider'] = provider
            candidate['model'] = model
            candidate.pop('savedDraftSourceSha', None)
            self.view_mode.set('修正案（未承認）')
            self._refresh_view(preserve_camera=True)
            self._refresh_buttons()
            self.caption.set('未承認の生成案を修正：' + describe_design_changes(original, revised)
                             + ' | 3D・入口・動線を確認して承認・破棄（保存前）')
            self.status.set('生成案の修正がB143に合格しました。承認済み履歴はまだ変更されていません。'
                            + (' ' + source_note if source_note else ''))
        self._start('未承認の生成案を1回修正しB143で検証中（自動再試行なし）',
                    work, done, cancel_event=cancel_event)

    def undo_or_restore(self):
        """Undo a new-draft iteration or cancel an unapproved revision."""
        candidate = self.pending_revision
        if candidate is not None:
            if candidate.get('kind') == 'new' and candidate.get('previousDraft') is not None:
                self.undo_unapproved_draft()
            elif candidate.get('kind') == 'revision':
                # A revision draft is not an approved history entry. Cancel it
                # and return to the untouched approved SOURCE in one action.
                self.reject_revision()
                self.status.set('未承認の部分修正を取り消しました。承認済みSOURCEと履歴は元のままです。')
            return
        self.restore_previous()

    def undo_unapproved_draft(self):
        """Restore one earlier unapproved candidate; never infer/save.

        Both source versions must be reproducible by the exact pinned engine.
        A changed approved-history head blocks this in-memory operation.
        """
        candidate = self.pending_revision
        if (self.busy or candidate is None or candidate.get('kind') != 'new'
                or candidate.get('previousDraft') is None):
            return
        engine = self.manager.active_path
        previous = candidate['previousDraft']
        if engine is None or candidate['engineSha'] != self.manager.active_sha:
            messagebox.showerror('生成案の保護', 'B143エンジンが変更されました。元の案に戻せません。')
            return

        def work():
            head = self.history.head()
            if (head['revisionId'] if head else None) != candidate['expectedHead']:
                raise StudioError('保存済み履歴が変更されました。未承認案の復元を停止しました')
            current = run_bridge(engine, candidate['design'])
            if (current['sourceSha256'] != candidate['scene']['sourceSha256']
                    or current['geometrySha256'] != candidate['scene']['geometrySha256']):
                raise StudioError('現在表示中の未承認案をSOURCEで再現できません')
            restored = run_bridge(engine, previous['design'])
            if (restored['sourceSha256'] != previous['scene']['sourceSha256']
                    or restored['geometrySha256'] != previous['scene']['geometrySha256']):
                raise StudioError('修正前の案を固定B143で再現できません')
            return restored

        def done(scene):
            if self.pending_revision is not candidate or candidate.get('previousDraft') is not previous:
                raise StudioError('未承認案が切り替わりました。古い復元結果は破棄しました')
            head = self.history.head()
            if (head['revisionId'] if head else None) != candidate['expectedHead']:
                raise StudioError('保存済み履歴が変更されました。復元結果は採用しません')
            candidate['design'] = copy.deepcopy(previous['design'])
            candidate['scene'] = scene
            candidate['provider'] = previous['provider']
            candidate['model'] = previous['model']
            candidate.pop('genericReview', None)
            if 'genericReview' in previous:
                candidate['genericReview'] = copy.deepcopy(previous['genericReview'])
            candidate['editScope'] = copy.deepcopy(previous.get('editScope'))
            self.edit_scope = copy.deepcopy(previous.get('editScope'))
            self.edit_scope_radius.set(str(self.edit_scope['radius']) if self.edit_scope else '2')
            self._update_edit_scope_label()
            del candidate['previousDraft']  # One step back; no hidden redo chain.
            # Even identical SOURCE can have different persisted Undo metadata.
            candidate.pop('savedDraftSourceSha', None)
            candidate['delta'] = None
            self._generic_prepared_request = None
            self.view_mode.set('修正案（未承認）')
            self._refresh_view()
            self._refresh_buttons()
            self.caption.set('修正前の未承認案を復元しました。3Dを確認して修正または承認できます。')
            self.status.set('修正前の案を固定B143で再確認しました。追加AI推論・保存・ワールド操作なし。')

        self._start('修正前の未承認案をSOURCE再検証して復元中', work, done)

    def approve_revision(self):
        candidate = self.pending_revision
        if not candidate or self.busy:
            return
        # The user may be looking at the original building, an abstract
        # difference image, or a terrain overlay. One click switches to the
        # actual candidate first; only a subsequent deliberate click commits.
        # Normal review already starts on this view, so it needs no extra step.
        if self.view_mode.get() != '修正案（未承認）':
            self.view_mode.set('修正案（未承認）')
            self._refresh_view(preserve_camera=True)
            self.status.set('承認する作品を3Dに表示しました。確認してからもう一度「承認」を押してください。')
            return
        engine = self.manager.active_path
        if candidate.get('kind') == 'new':
            if engine is None or self.manager.active_sha != candidate['engineSha']:
                messagebox.showerror('生成案の承認を保留', '使用中のB143エンジンが変わりました。')
                return
            def work():
                # Final B143 verification precedes the first history commit.
                scene = run_bridge(engine, candidate['design'])
                if (scene['sourceSha256'] != candidate['scene']['sourceSha256']
                        or scene['geometrySha256'] != candidate['scene']['geometrySha256']):
                    raise StudioError('生成案を承認前に再検証できませんでした')
                return scene
            def done(scene):
                # Existing RevisionStore enforces the expected-head lease even
                # if another process changed the active project mid-request.
                self._display_design(candidate['design'], scene, candidate['provider'],
                                     candidate['model'], '利用者が3Dを確認して承認 / 施工なし',
                                     expected_head_id=candidate['expectedHead'])
                self._remove_candidate_draft_files(candidate)
                self.pending_revision = None
                self.view_mode.set('作品のみ')
                self._refresh_view()
                self._refresh_buttons()
                self.status.set('新しい作品を承認・保存しました。Minecraftワールドは未変更です。')
            self._start('新規生成案を承認前にSOURCE再検証（ワールド未接続）', work, done)
            return
        if (engine is None or self.manager.active_sha != candidate['engineSha']
                or self.current_snapshot is None or self.scene is None
                or self.current_snapshot['revisionId'] != candidate['parentId']
                or self.scene['geometrySha256'] != candidate['parentGeometrySha256']):
            messagebox.showerror('修正案の承認を保留', '元の設計またはMABエンジンが変更されました。')
            return
        def work():
            # Recompile both approved and draft source before accepting.
            before = run_bridge(engine, self.design)
            after = run_bridge(engine, candidate['design'])
            if (before['geometrySha256'] != candidate['parentGeometrySha256'] or
                    before['sourceSha256'] != self.current_snapshot['sourceSha256']):
                raise StudioError('元の設計の再検証に失敗しました')
            if (after['geometrySha256'] != candidate['scene']['geometrySha256']
                    or after['sourceSha256'] != candidate['scene']['sourceSha256']):
                raise StudioError('修正案の再検証でSOURCEが一致しません')
            assert_changes_within_scope(before, after, candidate.get('editScope'))
            return after
        def done(scene):
            # Only here does the existing append-only RevisionStore commit.
            self._display_design(candidate['design'], scene, candidate['provider'],
                                 candidate['model'], '承認されたAI修正 / 施工なし',
                                 operation='revision')
            self._remove_candidate_draft_files(candidate)
            self.pending_revision = None
            self._refresh_buttons()
            # After approval show the actual saved building, not abstract
            # comparison colors. '変更差分' remains an optional view.
            self.view_mode.set('作品のみ')
            self._refresh_view()
            self.status.set('承認済み：設計履歴だけ更新しました。Minecraftワールドは未変更です。')
        self._start('承認前のSOURCE真正再検証（ワールド書き込みなし）',work,done)

    def reject_revision(self):
        if self.pending_revision is None or self.busy:
            return
        candidate = self.pending_revision
        was_new = candidate.get('kind') == 'new'
        self._remove_candidate_draft_files(candidate)
        self._generic_prepared_request = None
        self.pending_revision = None
        self.edit_scope = None
        self._update_edit_scope_label()
        if isinstance(self.preview, NativeVoxelPreview):
            self.preview.set_edit_scope(None)
        self.view_mode.set('作品のみ')
        self._refresh_view()
        self._update_engine_label()
        self.caption.set('AI生成案を破棄しました。保存済み作品と履歴は維持しています。' if was_new else
                         'AI修正案を却下しました。承認済みの元設計と履歴を維持しています。')
        self.status.set('未承認案を破棄しました。Minecraftワールドは未変更です。')

    def _remove_candidate_draft_files(self, candidate):
        """Retire only draft files attached to an explicitly approved/rejected proposal."""
        folder = (self.manager.root / 'unapproved-drafts').resolve()
        for raw in candidate.get('savedDraftPaths', []):
            try:
                path = Path(raw).resolve()
                if path.parent == folder and path.suffix.lower() == '.json':
                    path.unlink(missing_ok=True)
            except (OSError, ValueError):
                # A failed cleanup must not obstruct an explicit decision or
                # touch files outside the Studio draft folder.
                continue

    def restore_previous(self):
        engine=self.manager.active_path
        if engine is None:
            return
        def done(data):
            self.failed_generation = None
            self.current_snapshot=data
            self.design=data['design']
            self.scene=data['scene']
            self._sync_preview_outputs(self.design, self.scene)
            self.delta=None
            self.view_mode.set('作品のみ')
            self._refresh_view()
            self._refresh_buttons()
            self.caption.set('過去の設計を新しい履歴として復元しました（ワールドは変更されていません）')
        self._start('真正MABで旧設計を再検証してプレビューだけ戻す',
                    lambda:self.history.restore_previous(engine_commit=self.manager.active_sha,
                          verify=lambda design:run_bridge(engine,design)),done)

    def load_saved_design(self):
        if self.pending_revision is not None:
            return
        engine=self.manager.active_path
        if engine is None:
            messagebox.showwarning('エンジン未導入','先にB143を導入してください。')
            return
        def work():
            old=self.history.head()
            if old is None:
                raise StudioError('保存された設計履歴はありません')
            scene=run_bridge(engine, old['design'])
            if scene['geometrySha256'] != old['geometrySha256']:
                raise StudioError('保存された設計とMAB出力が一致しません')
            return old,scene
        def done(data):
            old,scene=data
            self.failed_generation = None
            self.current_snapshot=old
            self.design=old['design']
            self.scene=scene
            self._sync_preview_outputs(self.design, self.scene)
            self.delta=None
            self._refresh_view()
            self._refresh_buttons()
            self.export_btn.configure(state='normal')
            self.caption.set('保存された設計を真正MABで再検証しました。Minecraftの施工記録ではありません')
        self._start('保存した履歴を真正MABで再検証中',work,done)

    def browse_saved_designs(self):
        """Pick any verified previous SOURCE snapshot, including older projects."""
        if self.pending_revision is not None or self.busy:
            return
        def done(items):
            if not items:
                messagebox.showinfo('保存済み設計', '安全に読み出せる保存済み設計はありません。')
                return
            dialog=tk.Toplevel(self)
            dialog.title('過去の建築一覧 — SOURCE履歴のみ')
            dialog.geometry('760x420')
            dialog.transient(self)
            dialog.grab_set()
            ttk.Label(dialog, text='保存済みの設計を選んで開く（最大100件）。Minecraftワールドは変更しません。',
                      wraplength=720).pack(padx=14,pady=(12,8),anchor='w')
            frame=ttk.Frame(dialog,padding=(12,0,12,8))
            frame.pack(fill='both',expand=True)
            frame.columnconfigure(0,weight=1)
            frame.rowconfigure(0,weight=1)
            table=ttk.Treeview(frame,columns=('title','operation','revision'),show='headings',selectmode='browse')
            for name,width,label in [('title',390,'建築名'),('operation',100,'履歴種類'),('revision',190,'履歴ID')]:
                table.heading(name,text=label)
                table.column(name,width=width)
            bar=ttk.Scrollbar(frame,orient='vertical',command=table.yview)
            table.configure(yscrollcommand=bar.set)
            table.grid(row=0,column=0,sticky='nsew')
            bar.grid(row=0,column=1,sticky='ns')
            ids=set()
            for item in items:
                rid=item['revisionId']
                ids.add(rid)
                title=('● ' if item['isCurrent'] else '') + item['title']
                table.insert('', 'end',iid=rid,values=(title[:90],item['operation'],rid[:16]+'…'))
            if items:table.selection_set(items[0]['revisionId'])
            def select(*_):
                selection=table.selection()
                if not selection or selection[0] not in ids:return
                rid=selection[0]
                dialog.grab_release()
                dialog.destroy()
                self._open_saved_revision(rid)
            buttons=ttk.Frame(dialog,padding=(12,0,12,12))
            buttons.pack(fill='x')
            ttk.Button(buttons,text='選択した設計を開く',command=select).pack(side='left')
            ttk.Button(buttons,text='キャンセル',command=dialog.destroy).pack(side='right')
            table.bind('<Double-1>',select)
        self._start('過去の建築履歴を読み込み中（ワールド操作なし）',
                    lambda:self.history.list_saved(),done)

    def _open_saved_revision(self, revision_id: str):
        if self.busy or self.pending_revision is not None:return
        engine=self.manager.active_path
        if engine is None:
            messagebox.showwarning('MAB未導入','先に確認済みエンジンを導入してください。')
            return
        previous=self.history.head()
        expected=previous['revisionId'] if previous is not None else None
        def done(snapshot):
            self.edit_scope = None
            self._update_edit_scope_label()
            self.failed_generation = None
            self.current_snapshot=snapshot
            self.design=snapshot['design']
            self.scene=snapshot['scene']
            self._sync_preview_outputs(self.design, self.scene)
            self.delta=None
            self.terrain=None
            self.terrain_report=None
            self.pending_revision=None
            self.view_mode.set('作品のみ')
            self._refresh_view()
            self._refresh_buttons()
            self.export_btn.configure(state='normal')
            self.caption.set('過去の設計「'+self.design['title']+'」を真正MABで照合して開きました（ワールド未変更）')
        self._start('保存済みSOURCEを真正MABで検証して開く',
                    lambda:self.history.open_saved(
                        revision_id,verify=lambda d:run_bridge(engine,d),expected_head_id=expected),done)

    def export_design(self):
        """Export the currently visible APPROVED model, never a stale latest file."""
        if self.scene is None or self.design is None or self.busy:
            return
        if self.pending_revision is not None:
            messagebox.showwarning('修正案は未承認', '承認済みの設計だけを保存できます。')
            return
        self._export_source(self.design, self.scene)

    def export_draft_source(self):
        """Save a review copy that will reopen as a draft after restart."""
        draft = self.pending_revision
        if draft is None or self.busy:
            return
        engine = self.manager.active_path
        if engine is None or self.manager.active_sha not in PROJECT_ENGINE_SHAS or self.manager.active_sha != draft['engineSha']:
            messagebox.showwarning('固定B143未導入', '固定B143が一致しないため未承認案を保存できません。')
            return
        try:
            head = self.history.head()
            head_id = head['revisionId'] if head else None
            if head_id != draft.get('expectedHead'):
                raise StudioError('承認済み履歴HEADが変わりました。未承認案の保存をHOLDしました')
        except (StudioError, OSError, ValueError, TypeError) as exc:
            messagebox.showerror('未承認案の保存をHOLD', str(exc), parent=self)
            return
        name = ''.join(c for c in draft['design'].get('id', 'building')
                       if c.isascii() and (c.isalnum() or c in '-_'))[:45] or 'building'
        folder = self.manager.root / 'unapproved-drafts'
        filename = folder / (name + '-' + datetime.now().strftime('%Y%m%d-%H%M%S-')
                             + uuid.uuid4().hex[:8] + '-unapproved.json')
        metadata = {
            'draftKind': draft.get('kind', 'new'),
            'origin': ('revision' if draft.get('kind') == 'revision' else
                       'v11-external' if draft.get('provider') == 'V11_EXTERNAL_SOURCE' else
                       'offline-detail-edit' if draft.get('provider') == 'OFFLINE_DETAIL_EDIT' else
                       'offline-composition' if draft.get('provider') == 'OFFLINE_COMPOSITION' else
                       'offline-sample' if draft.get('provider') == 'OFFLINE_SAMPLE' else 'new-ai'),
            'engineSha': draft['engineSha'],
            'expectedHead': draft.get('expectedHead'),
            'expectedHeadSnapshotSha256': head.get('snapshotSha256') if head else None,
            'editScope': copy.deepcopy(draft.get('editScope') if draft.get('kind') == 'revision'
                                       else self.edit_scope),
            'provider': str(draft.get('provider', ''))[:80],
            'model': str(draft.get('model', ''))[:180],
        }
        if 'genericReview' in draft:
            metadata['genericReview'] = copy.deepcopy(draft['genericReview'])
        if draft.get('kind') == 'revision':
            metadata['parentId'] = draft.get('parentId')
            metadata['parentGeometrySha256'] = draft.get('parentGeometrySha256')
        elif draft.get('previousDraft') is not None:
            previous = draft['previousDraft']
            metadata['previousDraft'] = dict(
                design=copy.deepcopy(previous['design']),
                sourceSha256=previous['scene']['sourceSha256'],
                geometrySha256=previous['scene']['geometrySha256'],
                provider=previous['provider'], model=previous['model'],
                editScope=copy.deepcopy(previous.get('editScope')))
            if 'genericReview' in previous:
                metadata['previousDraft']['genericReview'] = copy.deepcopy(previous['genericReview'])
        design = json.loads(json.dumps(draft['design'], ensure_ascii=False))
        source_sha = draft['scene']['sourceSha256']
        geometry_sha = draft['scene']['geometrySha256']
        def work():
            return save_unapproved_draft(filename, design, metadata, source_sha,
                                         geometry_sha, lambda d: run_bridge(engine, d))
        def done(path):
            if self.pending_revision is not draft:
                raise StudioError('保存中に未承認案が切り替わりました')
            draft.setdefault('savedDraftPaths', []).append(str(path.resolve()))
            draft['savedDraftSourceSha'] = source_sha
            self._refresh_buttons()
            self.status.set('未承認案を保存しました。承認済み履歴には登録していません: ' + str(path))
            messagebox.showinfo('未承認案を保存しました',
                '次回起動時にレビューを再開できます。\n'
                'この保存は承認や正式履歴への登録ではありません。\n\n' + str(path), parent=self)
        self._start('未承認案を固定B143で再検証して保存', work, done)

    def _export_source(self, design, scene, *, draft=False):
        engine = self.manager.active_path
        if engine is None:
            messagebox.showwarning('MAB未導入','確認済みB143エンジンが必要です。')
            return
        name = ''.join(c for c in design.get('id','building') if c.isascii() and
                       (c.isalnum() or c in '-_'))[:45] or 'building'
        label = '未承認案' if draft else '承認済み'
        suffix = '-unapproved-source.json' if draft else '-source.json'
        filename = filedialog.asksaveasfilename(
            title=label+'のSOURCE JSONを書き出す（アプリ内履歴とは別）',
            defaultextension='.json', initialfile=name+suffix,
            filetypes=[('SOURCE JSON', '*.json')])
        if not filename:
            return
        # Copy bound source/geometry on GUI thread, verify with real MAB worker.
        design = json.loads(json.dumps(design, ensure_ascii=False))
        source_sha = scene['sourceSha256']
        geometry_sha = scene['geometrySha256']
        def work():
            return export_verified_source(filename, design, source_sha,
                                          geometry_sha, lambda d:run_bridge(engine,d))
        def done(path):
            self.status.set(label+'のSOURCEを検証して書き出しました: '+str(path))
            if draft:
                messagebox.showinfo('未承認案のSOURCEを書き出しました',
                    '保存先: '+str(path)+'\n\n再起動後は「V11のSOURCE/成果物JSONを読み込む」で未承認案として開けます。'
                    '\n建築履歴への登録と施工には承認が必要です。')
                return
            messagebox.showinfo('SOURCE JSON保存完了',
                '保存先: '+str(path)+'\n\nこれはSOURCE JSONの書き出しです。アプリ内の建築履歴とは別のファイルです。'
                '\n承認した修正案は建築履歴に自動保存されます。Minecraft施工許可やワールドの復元にはなりません。')
        self._start(label+'の設計をSOURCE再検証してJSON保存',work,done)


def main():
    if '--saved-native-selfcheck' in sys.argv:
        # Explicit read-only, saved SOURCE native VTK proof. Never switch head.
        from app.saved_native_selfcheck import main as saved_native_main
        return saved_native_main([v for v in sys.argv[1:] if v != '--saved-native-selfcheck'])
    if '--native-selfcheck' in sys.argv:
        # Exercise native VTK from INSIDE the actual frozen executable.
        # Synthetic read-only geometry only; never invokes the LLM or Minecraft.
        from app.native_selfcheck import main as native_main
        return native_main([v for v in sys.argv[1:] if v != '--native-selfcheck'])
    if '--acceptance' in sys.argv:
        # Explicit model-inference acceptance. Reports evidence to the chosen
        # path, but does not save a user project or touch Minecraft.
        from app.acceptance import run_acceptance
        return run_acceptance(sys.argv[1:])
    if '--smoke' in sys.argv:
        # Explicit release-test command.  No Minecraft connection or world
        # writes; GUI and optional real pinned B143 are checked in isolation.
        from app.smoke import run_smoke
        return run_smoke(Studio, sys.argv[1:])
    # No silent traceback in a --windowed packaged application.  A missing
    # private Node or bridge must be visible instead of depending on PATH.
    try:
        from app.release_runtime import verify_packaged_runtime
        verify_packaged_runtime()
        Studio().mainloop()
    except (StudioError, OSError, ValueError) as exc:
        try:
            from tkinter import messagebox as startup_messagebox
            startup_messagebox.showerror('MAB Studioを起動できません', str(exc)[:500])
        except (tk.TclError, RuntimeError):
            # PyInstaller --windowed may set sys.stderr to None; do not raise
            # a second exception while handling a startup failure.
            if sys.stderr is not None:
                print('MAB Studio startup failed: ' + str(exc)[:500], file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
