"""Batch input, table, progress and saved file details."""

import tkinter as tk
from tkinter import ttk

from .result_card import ResultCard, STATUS_COLORS
from .style import BG, BLUE, CARD, MUTED, card, label


STATES = {
    "suspicious": "Есть признаки",
    "not_detected": "Нет срабатывания",
    "insufficient_domain_support": "Без решения",
    "unsupported": "Не поддерживается",
    "analysis_error": "Ошибка анализа",
    "waiting": "Ожидает",
    "running": "Анализ",
    "unchecked": "Не проверен",
}
FILTERS = {
    "Все файлы": None, "Обнаружены признаки": "suspicious", "Признаки не обнаружены": "not_detected",
    "Оценка без решения": "insufficient_domain_support", "Неподдерживаемые": "unsupported",
    "Ошибки": "analysis_error", "Непроверенные": "unchecked",
}
COLUMNS = (
    ("name", "Имя файла", 155), ("path", "Относительный путь", 120), ("size", "Байт", 58),
    ("format", "Формат", 55), ("resolution", "Размер, px", 70), ("state", "Состояние", 133),
    ("model", "Модель", 100), ("score_type", "Тип скора", 75), ("score", "Скор", 70),
    ("threshold", "Порог", 68), ("elapsed", "Время, мс", 72),
)


class BatchView(tk.Frame):
    def __init__(self, parent, reveal_details):
        super().__init__(parent, bg=BG)
        self.reveal_details = reveal_details
        self.mode = tk.StringVar(self, "standard")
        self.recursive = tk.BooleanVar(self)
        self.filter = tk.StringVar(self, next(iter(FILTERS)))
        self.state = tk.StringVar(self, "Добавьте файлы или выберите папку")
        self.time = tk.StringVar(self, "")
        self.counts = tk.StringVar(self, "")
        self.coverage = tk.StringVar(self, "")
        self.sort_column, self.descending = None, False
        self.rows = {}
        self.active_record = None
        self.controls_panel = card(self)
        self.controls_panel.pack(fill="x", pady=(0, 12))
        self._controls()
        self.table_panel = card(self)
        self.table_panel.pack(fill="x", pady=(0, 12))
        self._table()
        self.detail_panel = card(self)
        self.details = ResultCard(self.detail_panel)
        self.details.actions.pack_forget()
        self.details.pack(fill="x")

    def _controls(self):
        panel = self.controls_panel
        toolbar = tk.Frame(panel, bg=CARD)
        toolbar.pack(fill="x")
        self.add_files = ttk.Button(toolbar, text="Добавить файлы")
        self.add_folder = ttk.Button(toolbar, text="Выбрать папку")
        self.remove = ttk.Button(toolbar, text="Удалить")
        self.clear = ttk.Button(toolbar, text="Очистить")
        for button in (self.add_files, self.add_folder, self.remove, self.clear):
            button.pack(side="left", padx=(0, 6))
        self.recurse = ttk.Checkbutton(panel, text="Включать вложенные папки", variable=self.recursive,
                                      style="Mode.TCheckbutton")
        self.recurse.pack(anchor="w", pady=(4, 6))
        actions = tk.Frame(panel, bg=CARD)
        actions.pack(fill="x")
        self.radios = []
        for mode in ("Standard", "Research"):
            radio = ttk.Radiobutton(actions, text=mode, value=mode.lower(), variable=self.mode,
                                    style="Mode.TRadiobutton")
            radio.pack(side="left", padx=(0, 10))
            self.radios.append(radio)
        self.run = ttk.Button(actions, text="Запустить пакет", style="Accent.TButton")
        self.run.pack(side="left", padx=(4, 6))
        self.stop = ttk.Button(actions, text="Остановить")
        self.stop.pack(side="left")
        label(panel, "Strict · рабочая точка недоступна", fg=MUTED).pack(fill="x", pady=(4, 4))
        self.progress = ttk.Progressbar(panel, mode="determinate", maximum=1, takefocus=False)
        self.progress.pack(fill="x", pady=(0, 6))
        label(panel, textvariable=self.state, fg=BLUE, wrap=True).pack(fill="x")
        label(panel, textvariable=self.time, fg=MUTED, wrap=True).pack(fill="x")

    def _table(self):
        panel = self.table_panel
        label(panel, "Файлы и результаты", size=13, bold=True).pack(fill="x")
        label(panel, textvariable=self.counts, wrap=True).pack(fill="x", pady=(4, 0))
        label(panel, textvariable=self.coverage, fg=MUTED, wrap=True).pack(fill="x", pady=(0, 8))
        tools = tk.Frame(panel, bg=CARD)
        tools.pack(fill="x", pady=(0, 7))
        self.filters = ttk.Combobox(tools, textvariable=self.filter, values=tuple(FILTERS), width=23,
                                    state="readonly")
        self.filters.pack(side="left", padx=(0, 7))
        self.filters.bind("<<ComboboxSelected>>", lambda _: self.order_rows())
        self.details_button = ttk.Button(tools, text="Подробности", command=self.reveal_details)
        self.details_button.pack(side="left")
        holder = tk.Frame(panel, bg=CARD)
        holder.pack(fill="x")
        self.tree = ttk.Treeview(holder, columns=[key for key, _, _ in COLUMNS], show="headings", height=8)
        vertical = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(holder, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        self.tree.pack(fill="x")
        self.tree.bind("<MouseWheel>", self._table_wheel)
        for key, title, width in COLUMNS:
            command = (lambda col=key: self.sort(col)) if key in {"name", "state", "format", "elapsed"} else ""
            self.tree.heading(key, text=title, command=command, anchor="w")
            self.tree.column(key, width=width, minwidth=width, stretch=False,
                             anchor="e" if key in {"size", "elapsed", "threshold", "score"} else "w")
        for status, color in STATUS_COLORS.items():
            self.tree.tag_configure(status, foreground=color)
        actions = tk.Frame(panel, bg=CARD)
        actions.pack(fill="x", pady=(8, 0))
        self.export_buttons = {}
        for format in ("json", "csv", "txt"):
            button = ttk.Button(actions, text=f"Сохранить {format.upper()}")
            button.pack(side="left", padx=(0, 7))
            self.export_buttons[format] = button

    def _table_wheel(self, event):
        if self.tree.yview() == (0.0, 1.0):
            return None
        self.tree.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def reset_rows(self, items):
        self.tree.delete(*map(str, self.rows))
        self.rows.clear()
        self.filter.set(next(iter(FILTERS)))
        for index, item in enumerate(items):
            self.put(index, item, "waiting")
        self.order_rows()
        self.show_detail(None)

    def put(self, index, item, state, result=None):
        fmt = result.file_format if result else item.path.suffix.lstrip(".").upper()
        resolution = f"{result.image_width}×{result.image_height}" if result and result.image_width else ""
        if result is None:
            score_type, score = None, None
        elif result.threshold is not None:
            score_type, score = result.decision_score_type, result.decision_score
        else:
            score_type, score = result.ranking_score_type, result.ranking_score
        path = item.relative_path.as_posix() if item.relative_path else ""
        values = (
            item.path.name, path, item.stamp.size if item.stamp else "",
            fmt or "", resolution, STATES[state], result.model_id if result else "",
            score_type, f"{score:.6g}" if score is not None else "",
            f"{result.threshold:.6g}" if result and result.threshold is not None else "",
            f"{result.elapsed_ms:.2f}" if result else "",
        )
        values = tuple("" if value is None else value for value in values)
        self.rows[index] = (state, item.path.name.casefold(), (fmt or "").casefold(),
                            result.elapsed_ms if result is not None else None)
        iid = str(index)
        if self.tree.exists(iid):
            self.tree.item(iid, values=values, tags=(state,))
        else:
            self.tree.insert("", "end", iid=iid, values=values, tags=(state,))

    def sort(self, column):
        self.descending = not self.descending if column == self.sort_column else False
        self.sort_column = column
        for key, title, _ in COLUMNS:
            arrow = (" ↓" if self.descending else " ↑") if key == column else ""
            self.tree.heading(key, text=title + arrow)
        self.order_rows()

    def order_rows(self):
        state = FILTERS[self.filter.get()]
        indices = [index for index, row in self.rows.items() if state is None or row[0] == state]
        if self.sort_column == "elapsed":
            finished = [index for index in indices if self.rows[index][3] is not None]
            remaining = [index for index in indices if self.rows[index][3] is None]
            indices = sorted(finished, key=lambda idx: self.rows[idx][3], reverse=self.descending) + remaining
        elif self.sort_column is not None:
            position = {"state": 0, "name": 1, "format": 2}[self.sort_column]
            indices.sort(key=lambda idx: STATES[self.rows[idx][0]] if position == 0 else self.rows[idx][position],
                         reverse=self.descending)
        visible = tuple(map(str, indices))
        hidden = set(self.tree.selection()) - set(visible)
        if hidden:
            self.tree.selection_remove(*hidden)
        self.tree.set_children("", *visible)

    def show_detail(self, record):
        if record is self.active_record:
            return
        self.active_record = record
        if record is None:
            self.detail_panel.pack_forget()
        else:
            self.details.title.configure(text=f"Результат · {record.job.path.name}")
            self.details.show(record.result)
            self.detail_panel.pack(fill="x", pady=(0, 10))

    def enable(self, *, idle, has_items, can_stop, has_result, can_remove):
        buttons = [(self.add_files, idle), (self.add_folder, idle), (self.recurse, idle),
                   (self.remove, idle and can_remove), (self.clear, idle and has_items),
                   (self.run, idle and has_items), (self.stop, can_stop),
                   (self.details_button, self.active_record is not None)]
        buttons += [(radio, idle) for radio in self.radios]
        buttons += [(button, idle and has_result) for button in self.export_buttons.values()]
        for button, enabled in buttons:
            button.state(["!disabled" if enabled else "disabled"])

    def show_totals(self, summary, final):
        total, checked, remaining = summary["total"], summary["completed"], summary["remaining"]
        counts = summary["statuses"]
        tail = f"Непроверено {remaining}" if final else f"Осталось {remaining}"
        self.counts.set(f"Добавлено {total}  ·  Проверено {checked}  ·  {tail}\n"
                        f"Признаки {counts['suspicious']}  ·  Нет срабатывания {counts['not_detected']}  ·  "
                        f"Без решения {counts['insufficient_domain_support']}  ·  "
                        f"Не поддерживается {counts['unsupported']}  ·  Ошибки {counts['analysis_error']}")
        if total:
            self.coverage.set(f"Покрытие решением {summary['binary_coverage']:.1%}  ·  "
                              f"Покрытие скором {summary['score_coverage']:.1%}  ·  "
                              f"Время ядра {summary['processing_ms']/1000:.2f} с")
        else:
            self.coverage.set("")
        self.progress.configure(maximum=max(1, total), value=checked)
