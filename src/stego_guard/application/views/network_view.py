"""Network capture controls, extracted objects and saved results."""

import tkinter as tk
from tkinter import ttk

from ..export import STATUS_TEXT
from ..network.reporting import FRAME_TIME, OBJECT_LABELS, PRIVACY, REASONS
from .result_card import ResultCard
from .style import BG, BLUE, CARD, MUTED, card, label


COLUMNS = (
    ("name", "Имя объекта", 155), ("format", "Формат", 56), ("size", "Байт", 62),
    ("px", "Размер, px", 70), ("protocol", "Протокол", 78), ("source", "Сетевой источник", 135),
    ("state", "Состояние", 146), ("model", "Модель", 105), ("type", "Тип скора", 75),
    ("score", "Скор", 74), ("time", "мс", 65),
)


class NetworkView(tk.Frame):
    def __init__(self, parent, reveal):
        super().__init__(parent, bg=BG)
        self.reveal = reveal
        self.mode = tk.StringVar(self, "standard")
        self.tool = tk.StringVar(self)
        self.capture = tk.StringVar(self, "Дамп не выбран")
        self.capture_hash = tk.StringVar(self)
        self.status = tk.StringVar(self, "Выберите сохранённый PCAP или PCAPNG")
        self.counters = tk.StringVar(self)
        self._running_progress = False
        self._controls()
        self._table()
        self.detail_panel = card(self)
        self.network_title = label(self.detail_panel, size=13, bold=True, wrap=True)
        self.network_title.pack(fill="x")
        self.network_meta = label(self.detail_panel, fg=MUTED, wrap=True)
        self.network_meta.pack(fill="x", pady=(5, 12))
        self.detail = ResultCard(self.detail_panel, empty_note="Стегоанализ этого объекта ещё не выполнен.")
        self.detail.actions.pack_forget()
        self.detail.pack(fill="x")

    def _controls(self):
        panel = card(self)
        panel.pack(fill="x", pady=(0, 12))
        buttons = tk.Frame(panel, bg=CARD)
        buttons.pack(fill="x")
        self.choose = ttk.Button(buttons, text="Выбрать дамп")
        self.choose.pack(side="left", padx=(0, 6))
        self.extract = ttk.Button(buttons, text="Извлечь изображения", style="Accent.TButton")
        self.extract.pack(side="left", padx=(0, 6))
        self.stop = ttk.Button(buttons, text="Остановить")
        self.stop.pack(side="left")
        label(panel, textvariable=self.tool, fg=BLUE, wrap=True).pack(fill="x", pady=(7, 0))
        label(panel, textvariable=self.capture, wrap=True).pack(fill="x")
        label(panel, textvariable=self.capture_hash, fg=MUTED, wrap=True, size=9).pack(fill="x")
        self.progress = ttk.Progressbar(panel, mode="determinate", maximum=1)
        self.progress.pack(fill="x", pady=(6, 4))
        label(panel, textvariable=self.status, fg=BLUE, wrap=True).pack(fill="x")

    def _table(self):
        panel = card(self)
        panel.pack(fill="x", pady=(0, 12))
        label(panel, "Изображения из HTTP", size=13, bold=True).pack(fill="x")
        label(panel, textvariable=self.counters, wrap=True).pack(fill="x", pady=(4, 6))
        modes = tk.Frame(panel, bg=CARD)
        modes.pack(fill="x", pady=(0, 6))
        self.radios = []
        for value in ("Standard", "Research"):
            radio = ttk.Radiobutton(modes, text=value, value=value.lower(), variable=self.mode,
                                    style="Mode.TRadiobutton")
            radio.pack(side="left", padx=(0, 6))
            self.radios.append(radio)
        self.all = ttk.Button(modes, text="Анализ всех")
        self.all.pack(side="left", padx=(3, 5))
        self.selected = ttk.Button(modes, text="Анализ выбранных")
        self.selected.pack(side="left")
        label(panel, "Strict · рабочая точка недоступна", fg=MUTED, size=9).pack(fill="x")
        holder = tk.Frame(panel, bg=CARD)
        holder.pack(fill="x")
        self.tree = ttk.Treeview(holder, columns=[key for key, _, _ in COLUMNS], show="headings", height=7)
        vertical = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(holder, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        self.tree.pack(fill="x")
        self.tree.bind("<MouseWheel>", self._table_wheel)
        for key, title, size in COLUMNS:
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, width=size, minwidth=size, stretch=False)
        self.tree.tag_configure("suspicious", foreground="#FBCB7A")
        self.tree.tag_configure("analysis_error", foreground="#FDA4AF")
        buttons = tk.Frame(panel, bg=CARD)
        buttons.pack(fill="x", pady=(8, 0))
        self.details_button = ttk.Button(buttons, text="Подробности", command=self.reveal)
        self.details_button.pack(side="left", padx=(0, 6))
        self.export_buttons = {}
        for format in ("json", "csv", "txt"):
            button = ttk.Button(buttons, text=f"Сохранить {format.upper()}")
            button.pack(side="left", padx=(0, 5))
            self.export_buttons[format] = button
        label(panel, PRIVACY, fg=MUTED, size=9, wrap=True).pack(fill="x", pady=(5, 0))

    def _table_wheel(self, event):
        if self.tree.yview() != (0.0, 1.0):
            self.tree.yview_scroll(-int(event.delta / 120), "units")
            return "break"
        return None

    def progress_state(self, *, extracting=False, done=0, total=1):
        if extracting:
            if not self._running_progress:
                self.progress.configure(mode="indeterminate")
                self.progress.start(14)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", maximum=max(1, total), value=done)
        self._running_progress = extracting

    def row(self, item, result=None, label_text=None):
        source = f"{item.sender.ip}:{item.sender.port}" if item.sender else ""
        status = label_text or OBJECT_LABELS[item.state]
        score_type, score = None, None
        if result is not None:
            status = STATUS_TEXT[result.status]
            if result.threshold is not None:
                score_type, score = result.decision_score_type, result.decision_score
            else:
                score_type, score = result.ranking_score_type, result.ranking_score
        columns = (
            item.name, item.format, item.size, f"{item.width}×{item.height}" if item.width else "",
            item.protocol, source, status, result.model_id if result else "", score_type,
            f"{score:.6g}" if score is not None else "", f"{result.elapsed_ms:.2f}" if result else "",
        )
        values = tuple("" if value is None else value for value in columns)
        tags = (result.status,) if result else ()
        if self.tree.exists(item.id):
            self.tree.item(item.id, values=values, tags=tags)
        else:
            self.tree.insert("", "end", iid=item.id, values=values, tags=tags)

    def show_detail(self, item, result=None):
        if item is None:
            self.detail_panel.pack_forget()
            return
        self.network_title.configure(text=f"{item.id} · {item.name}")
        source = f"{item.sender.ip}:{item.sender.port}" if item.sender else "Недоступно"
        destination = f"{item.receiver.ip}:{item.receiver.port}" if item.receiver else "Недоступно"
        frame_time = item.frame_time.isoformat() if item.frame_time else "Недоступно"
        reason = REASONS.get(item.reason, item.reason)
        lines = [
            f"{OBJECT_LABELS[item.state]} · {item.protocol} · Поток TCP {item.stream}",
            f"{source} → {destination} · Кадры {item.first_frame or '—'}–{item.last_frame or '—'}",
            f"{FRAME_TIME}: {frame_time}",
            f"MIME {item.mime or 'Недоступно'} · Размер {item.size if item.size is not None else '—'} байт",
            f"SHA-256 {item.sha256 or 'Недоступно'}",
        ]
        if reason:
            lines.append(reason)
        self.network_meta.configure(text="\n".join(lines))
        self.detail.show(result)
        self.detail_panel.pack(fill="x", pady=(0, 10))
