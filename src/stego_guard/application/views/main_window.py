"""Main window, sidebar and scrollable page area."""

import tkinter as tk
from tkinter import ttk

from .. import APP_VERSION, CORE_VERSION
from .analysis_view import AnalysisView
from .batch_view import BatchView
from .info import help_page, models
from .network_view import NetworkView
from .style import BG, BLUE, BORDER, MUTED, SIDEBAR, WELL, configure, label


PAGES = {
    "analysis": ("Анализ файла", "Одиночная проверка PNG и JPEG"),
    "batch": ("Пакетный анализ", "Последовательная проверка набора изображений"),
    "network": ("Сетевой трафик", "Извлечение PNG и JPEG из сохранённых PCAP и PCAPNG"),
    "history": ("История", "Сохранённые задания и результаты проверок"),
    "statistics": ("Статистика", "Распределения по сохранённой истории"),
    "settings": ("Настройки", "Локальное хранение, отчёты и сетевой инструмент"),
    "models": ("Модели", "Классификаторы и показатели независимой оценки"),
    "help": ("Справка", "Профили изображений, рабочие режимы и ограничения"),
}
NAV = (
    ("Стегоанализ", ("analysis", "batch", "network")),
    ("Результаты", ("history", "statistics")),
    ("Система", ("models", "settings", "help")),
)


class MainWindow:
    def __init__(self, root):
        self.root = root
        configure(root)
        root.title("StegoGuard-Next")
        # Leave space for Windows title bar and taskbar on smaller displays.
        width = min(1200, root.winfo_screenwidth() - 24)
        height = min(800, root.winfo_screenheight() - 85)
        root.geometry(f"{width}x{height}")
        root.minsize(min(735, width), min(485, height))
        self.footer = tk.StringVar(root, "Выберите изображение")
        self.data_notice = tk.StringVar(root)
        self.buttons = {}
        self.page = None
        self._sidebar()
        main = tk.Frame(root, bg=BG)
        main.pack(fill="both", expand=True)
        header = tk.Frame(main, bg=BG, padx=21, pady=13)
        header.pack(fill="x")
        self.title = label(header, bg=BG, size=23, bold=True)
        self.title.pack(fill="x")
        self.subtitle = label(header, bg=BG, fg=MUTED, wrap=True)
        self.subtitle.pack(fill="x")
        status_bar = tk.Frame(main, bg=WELL, padx=21, pady=6)
        status_bar.pack(side="bottom", fill="x")
        label(status_bar, bg=WELL, fg=BLUE, textvariable=self.footer, wrap=True).pack(fill="x")
        data_status = label(status_bar, bg=WELL, fg=MUTED, textvariable=self.data_notice, wrap=True)
        self.data_notice.trace_add("write", lambda *_: data_status.pack(fill="x")
                                   if self.data_notice.get() else data_status.pack_forget())
        area = tk.Frame(main, bg=BG)
        area.pack(fill="both", expand=True, padx=(21, 12))
        self.canvas = tk.Canvas(area, bg=BG, highlightthickness=0, takefocus=True)
        scroll = ttk.Scrollbar(area, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True, padx=(0, 7))
        self.body = tk.Frame(self.canvas, bg=BG)
        self.body_id = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(self.body_id, width=event.width))
        self.body.bind("<Configure>", self.update_scroll)
        root.bind("<MouseWheel>", self.wheel)
        root.bind("<Prior>", lambda _: self.canvas.yview_scroll(-1, "pages"))
        root.bind("<Next>", lambda _: self.canvas.yview_scroll(1, "pages"))
        root.bind("<FocusIn>", self.reveal)
        self.analysis = AnalysisView(self.body, self.footer)
        self.batch = BatchView(self.body, lambda: self.reveal_panel(self.batch.detail_panel))
        self.network = NetworkView(self.body, lambda: self.reveal_panel(self.network.detail_panel))
        self.pages = {"analysis": self.analysis, "batch": self.batch, "network": self.network,
                      "models": models(self.body), "help": help_page(self.body)}
        self.show("analysis")
        self.analysis.choose_button.focus_set()

    def _sidebar(self):
        side = tk.Frame(self.root, bg=SIDEBAR, width=211, highlightthickness=1,
                        highlightbackground=BORDER)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        inner = tk.Frame(side, bg=SIDEBAR, padx=11, pady=17)
        inner.pack(fill="both", expand=True)
        label(inner, "StegoGuard-Next", bg=SIDEBAR, size=16, bold=True).pack(fill="x", padx=4)
        label(inner, f"CPU   /   {APP_VERSION}", bg=SIDEBAR, fg=BLUE, size=9).pack(fill="x", padx=4, pady=(2, 10))
        for heading, items in NAV:
            label(inner, heading, bg=SIDEBAR, fg=MUTED, size=9, bold=True).pack(fill="x", padx=4, pady=(10, 4))
            for key in items:
                button = ttk.Button(inner, style="Nav.TButton", text=PAGES[key][0])
                button.pack(fill="x", pady=1)
                self.buttons[key] = button
                button.configure(command=lambda page=key: self.show(page))
                if key in ("history", "statistics", "settings"):
                    button.state(["disabled"])
        label(inner, f"Ядро {CORE_VERSION.rsplit('-', 1)[1]}", bg=SIDEBAR, fg=MUTED, size=9).pack(
            side="bottom", anchor="w", padx=4,
        )

    def show(self, page):
        if page not in self.pages:
            return
        if self.page is not None:
            self.pages[self.page].pack_forget()
            self.buttons[self.page].configure(style="Nav.TButton")
        self.page = page
        title, subtitle = PAGES[page]
        self.title.configure(text=title)
        self.subtitle.configure(text=subtitle)
        self.buttons[page].configure(style="Selected.Nav.TButton")
        self.pages[page].pack(fill="x")
        self.canvas.yview_moveto(0)
        self.update_scroll()
        if refresh := getattr(self.pages[page], "refresh", None):
            refresh()

    def update_scroll(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def reveal_panel(self, panel):
        if panel.winfo_ismapped():
            self.root.update_idletasks()
            position = panel.winfo_rooty() - self.body.winfo_rooty()
            self.canvas.yview_moveto(position / self.body.winfo_height())

    def wheel(self, event):
        if str(event.widget).startswith(str(self.canvas)):
            self.canvas.yview_scroll(-int(event.delta / 120), "units")

    def reveal(self, event):
        widget = event.widget
        if widget == self.canvas or not str(widget).startswith(str(self.body) + ".") or not widget.winfo_ismapped():
            return
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        height = self.canvas.winfo_height()
        bottom = top + widget.winfo_height()
        if self.body.winfo_height() > height and (top < 0 or bottom > height):
            offset = top if top < 0 else bottom - height
            self.canvas.yview_moveto((self.canvas.canvasy(0) + offset) / self.body.winfo_height())
