"""Real Tk overlay geometry; no Studio startup or local model."""
import os
import tkinter as tk
from tkinter import ttk

import pytest
from app.overlay_layout import ScrollableOverlay


@pytest.mark.parametrize('scale', [1.5, 2.0, 2.5])
def test_overlay_bounds_scroll_and_close(scale):
    if os.name != 'nt' and not os.environ.get('DISPLAY'):
        pytest.skip('Requires Tk display')
    root = tk.Tk()
    try:
        root.tk.call('tk', 'scaling', scale)
        root.geometry('990x690')
        root.update()
        overlay = ScrollableOverlay(root, '操作', lambda: overlay.place_forget())
        actions = []
        for i in range(24):
            button = ttk.Button(overlay.content, text='操作 '+str(i))
            button.pack(fill='x', pady=4)
            actions.append(button)
        overlay.show()
        root.update()
        assert overlay.winfo_x() >= 0 and overlay.winfo_y() >= 0
        assert overlay.winfo_x()+overlay.winfo_width() <= root.winfo_width()
        assert overlay.winfo_y()+overlay.winfo_height() <= root.winfo_height()
        assert overlay.canvas.yview()[1] < 1
        overlay.canvas.yview_moveto(1)
        root.update()
        last = actions[-1]
        assert last.winfo_rooty() >= overlay.canvas.winfo_rooty()
        assert last.winfo_rooty()+last.winfo_height() <= overlay.canvas.winfo_rooty()+overlay.canvas.winfo_height()
        root.geometry('700x450')
        root.update()
        assert overlay.winfo_y() >= 0
        assert overlay.winfo_y()+overlay.winfo_height() <= root.winfo_height()
        close = next(w for w in overlay.winfo_children() if isinstance(w, ttk.Button))
        assert close.winfo_ismapped()
        close.invoke()
        root.update()
        assert not overlay.winfo_ismapped()
    finally:
        root.destroy()
