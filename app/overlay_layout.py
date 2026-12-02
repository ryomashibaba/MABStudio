"""Bounded, scrollable Tk overlays for existing assistant controls."""
import tkinter as tk
from tkinter import ttk


class ScrollableOverlay(ttk.Frame):
    """Keep the close action visible; scroll content when it exceeds the window."""

    def __init__(self, parent, title, close, *, width=420):
        super().__init__(parent, style='Panel.TFrame', padding=12,
                         relief='solid', borderwidth=1)
        self._preferred_width = width
        ttk.Label(self, text=title, style='Section.TLabel').pack(anchor='w', pady=(0, 6))
        ttk.Button(self, text='閉じる', command=close,
                   style='Quiet.TButton').pack(side='bottom', fill='x', pady=(6, 0))
        region = ttk.Frame(self, style='Panel.TFrame')
        region.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(region, borderwidth=0, highlightthickness=0,
                                background='#ffffff', width=1, height=1)
        self.scrollbar = ttk.Scrollbar(region, orient='vertical', command=self.canvas.yview)
        self.scrollbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.content = ttk.Frame(self.canvas, style='Panel.TFrame')
        self._window = self.canvas.create_window((0, 0), window=self.content, anchor='nw')
        self.content.bind('<Configure>', self._content_changed)
        self.canvas.bind('<Configure>', self._canvas_changed)
        parent.bind('<Configure>', self._parent_changed, add='+')

    def _content_changed(self, _event=None):
        self.canvas.configure(scrollregion=(0, 0, self.content.winfo_width(),
                                           self.content.winfo_reqheight()))

    def _canvas_changed(self, event):
        self.canvas.itemconfigure(self._window, width=max(1, event.width))
        self._content_changed()

    def _parent_changed(self, event):
        if event.widget is self.master and self.winfo_manager() == 'place':
            self._fit()

    def _fit(self):
        # The content's natural height is independent of the canvas viewport.
        # The rest of the overlay is reserved for title, close, and padding.
        width = max(1, min(self._preferred_width, self.master.winfo_width()-24))
        chrome = self.winfo_reqheight() - self.canvas.winfo_reqheight()
        height = min(max(1, self.master.winfo_height()-24),
                     self.content.winfo_reqheight() + max(0, chrome))
        self.place(relx=0.5, rely=0.5, anchor='center',
                   width=width, height=max(1, height))

    def show(self):
        self.update_idletasks()
        self._fit()
        self.canvas.yview_moveto(0)
        self.lift()
