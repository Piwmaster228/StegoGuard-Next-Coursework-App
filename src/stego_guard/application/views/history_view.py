"""History list, filters and stored result details."""

import json
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

from ..storage.repository import Filters
from ..storage.reporting import date_display
from ..storage.statistics import period_bounds
from .result_card import ResultCard
from .style import BG, MUTED, card, label


KINDS = {"single": "Файл", "batch": "Пакет", "network": "Дамп"}
STATES = {
    "waiting": "В очереди", "running": "В работе", "completed": "Завершено", "stopped": "Остановлено",
    "interrupted": "Прервано", "failed": "Ошибка задания", "unchecked": "Не проверено",
    "not_selected": "Не выбрано", "extraction_error": "Ошибка извлечения",
}
SHORT_STATUS = {
    "suspicious": "Обнаружены признаки", "not_detected": "Признаки не обнаружены",
    "insufficient_domain_support": "Оценка без решения", "unsupported": "Не поддерживается",
    "analysis_error": "Ошибка анализа",
}
PERIODS = {"all": "За всё время", "today": "Сегодня", "week": "Последние 7 дней",
           "month": "Последние 30 дней", "custom": "Произвольный период"}
ORDERS = {"newest": "Сначала новые", "oldest": "Сначала ранние", "name": "По имени"}


def choice(parent, options, *, any_value=False, width=17):
    return ttk.Combobox(parent, values=(("Все",) if any_value else ()) + tuple(options.values()),
                        state="readonly", width=width)


def selected(combo, options):
    return next((key for key, text in options.items() if text == combo.get()), "")


def tree(parent, columns, *, height, selectmode="browse"):
    frame = ttk.Frame(parent)
    frame.pack(fill="x")
    table = ttk.Treeview(frame, columns=tuple(columns), show="headings", height=height, selectmode=selectmode)
    xbar = ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
    ybar = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
    table.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)
    for key, (title, width) in columns.items():
        table.heading(key, text=title, anchor="w")
        table.column(key, width=width, minwidth=width, stretch=key == "name")
    frame.columnconfigure(0, weight=1)
    table.grid(row=0, column=0, sticky="nsew")
    ybar.grid(row=0, column=1, sticky="ns")
    xbar.grid(row=1, column=0, sticky="ew")
    return table


def display_time(value, local):
    readable = date_display(value, local)
    return readable.replace("T", " ", 1)[:19] if readable else "—"


def duration(value):
    return "—" if value is None else f"{value / 1000:.2f} с"


class PeriodFields(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.period = choice(self, PERIODS, width=19)
        self.period.current(0)
        self.period.pack(side="left")
        self.custom = ttk.Frame(self)
        self.start, self.end = ttk.Entry(self.custom, width=12), ttk.Entry(self.custom, width=12)
        for text, widget in (("С", self.start), ("по", self.end)):
            ttk.Label(self.custom, text=text).pack(side="left", padx=(6, 3))
            widget.pack(side="left")
        self.period.bind("<<ComboboxSelected>>", self.show_range)

    def show_range(self, _=None):
        if selected(self.period, PERIODS) == "custom":
            self.custom.pack(side="left")
        else:
            self.custom.pack_forget()

    def bounds(self):
        return period_bounds(selected(self.period, PERIODS), self.start.get(), self.end.get())


class Pager(ttk.Frame):
    def __init__(self, parent, move):
        super().__init__(parent)
        self.previous = ttk.Button(self, text="←", width=3, command=lambda: move(-1))
        self.next = ttk.Button(self, text="→", width=3, command=lambda: move(1))
        self.caption = ttk.Label(self)
        for widget in (self.previous, self.caption, self.next):
            widget.pack(side="left", padx=(0, 6))
        self.show(0, False)

    def show(self, page, more):
        self.caption.configure(text=f"Страница {page + 1}")
        self.previous.state(["!disabled" if page else "disabled"])
        self.next.state(["!disabled" if more else "disabled"])


class HistoryView(tk.Frame):
    def __init__(self, parent, owner):
        super().__init__(parent, bg=BG)
        self.owner = owner
        self.job_page = self.item_page = 0
        self.ids, self.rows = (), {}
        self.filters = Filters()
        self.query = self.detail_query = 0
        self.notice = tk.StringVar(self)
        self._filters()
        label(self, bg=BG, fg=MUTED, textvariable=self.notice, wrap=True).pack(fill="x", pady=5)
        self.jobs = tree(self, {
            "date": ("Создано", 136), "kind": ("Тип", 58), "name": ("Имя", 140),
            "mode": ("Режим", 74), "state": ("Состояние", 98), "done": ("Проверки", 68),
            "flagged": ("Признаки", 68), "errors": ("Ошибки", 61), "time": ("Время", 66),
        }, height=5, selectmode="extended")
        self.jobs.bind("<<TreeviewSelect>>", lambda _: self.select_jobs())
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=7)
        self.pager = Pager(bar, self.move_jobs)
        self.pager.pack(side="left")
        ttk.Button(bar, text="Экспорт по фильтру", command=self.export_filtered).pack(side="right")
        selection_actions = ttk.Frame(self)
        selection_actions.pack(fill="x")
        self.export_selected = ttk.Button(selection_actions, text="Экспорт выбранных",
                                          command=lambda: owner.export_history(ids=self.ids))
        self.export_selected.pack(side="left", padx=(0, 6))
        self.delete_selected = ttk.Button(selection_actions, text="Удалить выбранные",
                                          command=lambda: owner.delete_history(self.ids))
        self.delete_selected.pack(side="left")
        self.details = ttk.Frame(self)
        self.items_title = ttk.Label(self.details, wraplength=680)
        self.items_title.pack(fill="x", pady=(10, 5))
        self.items = tree(self.details, {
            "name": ("Изображение", 150), "status": ("Статус", 166), "model": ("Модель", 104),
            "score": ("Скор ранжирования", 132), "threshold": ("Порог", 100), "format": ("Формат", 64),
        }, height=5)
        self.items.bind("<<TreeviewSelect>>", lambda _: self.select_item())
        self.item_pager = Pager(self.details, self.move_items)
        self.item_pager.pack(anchor="w", pady=5)
        self.item_export = ttk.Button(self.details, text="Экспорт выбранной проверки", command=self.export_item)
        self.item_export.pack(anchor="w", pady=(0, 5))
        self.context = label(self.details, bg=BG, fg=MUTED, wrap=True)
        self.context.pack(fill="x")
        panel = card(self.details)
        panel.pack(fill="x", pady=(5, 12))
        self.result = ResultCard(panel, empty_note="Выберите проверенное изображение из задания.")
        self.result.pack(fill="x")
        self.select_jobs()

    def _filters(self):
        controls = ttk.Frame(self)
        controls.pack(fill="x")
        self.name = ttk.Entry(controls, width=19)
        self.kind = choice(controls, KINDS, any_value=True)
        self.mode = choice(controls, {"standard": "Standard", "research": "Research"}, any_value=True)
        self.format = ttk.Combobox(controls, values=("", "PNG", "JPEG"), width=17)
        self.model = ttk.Entry(controls, width=19)
        self.status_values = SHORT_STATUS | {key: STATES[key] for key in ("unchecked", "not_selected", "extraction_error")}
        self.status = choice(controls, self.status_values, any_value=True)
        self.sort = choice(controls, ORDERS)
        for combo in (self.kind, self.mode, self.status, self.sort):
            combo.current(0)
        fields = (("Имя файла или задания", self.name), ("Тип анализа", self.kind), ("Режим", self.mode),
                  ("Формат", self.format), ("Идентификатор модели", self.model),
                  ("Статус элемента", self.status), ("Сортировка", self.sort))
        for index, (text, widget) in enumerate(fields):
            row, column = divmod(index, 3)
            ttk.Label(controls, text=text).grid(row=row * 2, column=column, sticky="w")
            widget.grid(row=row * 2 + 1, column=column, padx=(0, 5), pady=(0, 6), sticky="ew")
            controls.columnconfigure(column, weight=1)
        self.period = PeriodFields(controls)
        self.period.grid(row=6, column=0, columnspan=3, sticky="w", pady=(0, 5))
        ttk.Button(controls, text="Применить фильтры", style="Accent.TButton", command=self.apply).grid(
            row=7, column=0, columnspan=3, sticky="w")
        for entry in (self.name, self.format, self.model, self.period.start, self.period.end):
            entry.bind("<Return>", lambda _: self.apply())

    def apply(self):
        try:
            start, end = self.period.bounds()
        except (ValueError, OverflowError):
            self.notice.set("Введите начало и конец периода в формате ГГГГ-ММ-ДД.")
            return
        self.filters = Filters(self.name.get().strip(), start, end, selected(self.kind, KINDS),
                               self.mode.get().lower() if self.mode.current() > 0 else "",
                               self.format.get().strip().upper(), self.model.get().strip(),
                               selected(self.status, self.status_values), selected(self.sort, ORDERS))
        self.job_page = 0
        self.refresh()

    def move_jobs(self, step):
        self.job_page += step
        self.refresh()

    def refresh(self):
        if self.owner.history is None:
            return
        self.query += 1
        query = self.query
        self.notice.set("Загрузка истории…")
        self.owner.storage_call(self.owner.history.repository.list_jobs, self.filters, self.job_page,
                                done=lambda data: self.show_jobs(data) if self.query == query else None,
                                failed=lambda _: self.notice.set("История недоступна.") if self.query == query else None)

    def show_jobs(self, data):
        rows, more = data
        if not rows and self.job_page:
            self.job_page -= 1
            self.refresh()
            return
        local = self.owner.settings.time_display == "local"
        self.jobs.delete(*self.jobs.get_children())
        for job in rows:
            name = job["name"] + (" · извлечение" if job["phase"] == "extraction" else "")
            self.jobs.insert("", "end", iid=job["id"], values=(
                display_time(job["created_at"], local), KINDS[job["kind"]], name,
                (job["mode"] or "—").title(), STATES[job["state"]], f"{job['completed']}/{job['selected_count']}",
                job["suspicious"], job["errors"] + job["extraction_errors"] + int(job["reason"] is not None
                    and job["phase"] == "extraction" and job["state"] == "failed"), duration(job["elapsed_ms"]),
            ))
        self.pager.show(self.job_page, more)
        self.notice.set(("Время местное" if local else "Время UTC") if rows else
                        "Нет сохранённых заданий по выбранным условиям.")
        self.select_jobs()

    def select_jobs(self):
        self.ids = self.jobs.selection()
        for button in (self.export_selected, self.delete_selected):
            button.state(["!disabled" if self.ids else "disabled"])
        self.item_page = 0
        self.detail_query += 1
        self.details.pack_forget()
        if len(self.ids) == 1:
            self.load_items()

    def move_items(self, step):
        self.item_page += step
        self.load_items()

    def load_items(self):
        self.detail_query += 1
        query = self.detail_query
        self.owner.storage_call(self.owner.history.repository.details, self.ids[0], self.item_page,
                                done=lambda data: self.show_items(data) if self.detail_query == query else None)

    def show_items(self, data):
        job, rows, more = data
        if job is None:
            self.refresh()
            return
        self.items.delete(*self.items.get_children())
        self.rows = {}
        local = self.owner.settings.time_display == "local"
        metadata = json.loads(job["capture_json"]) if job["capture_json"] else {}
        title = f"{job['name']} · {STATES[job['state']]}"
        if job["reason"]:
            title += f" · {job['reason']}"
        if metadata:
            title += (f"\n{metadata['format'] or '—'} · TShark {metadata['tshark_version'] or '—'} · "
                      f"Кадров {metadata['packets'] if metadata['packets'] is not None else '—'}\n"
                      f"SHA-256 {metadata['sha256'] or '—'}")
        self.items_title.configure(text=title)
        for row in rows:
            item = str(row["ordinal"])
            result = json.loads(row["result_json"]) if row["result_json"] else None
            self.rows[item] = (row, result)
            status = SHORT_STATUS[row["status"]] if result else STATES[row["state"]]
            score = result["ranking_score"] if result else None
            threshold = result["threshold"] if result else None
            self.items.insert("", "end", iid=item, values=(
                row["name"], status, row["model"] or "—", "—" if score is None else score,
                "—" if threshold is None else threshold, row["format"] or "—",
            ))
        self.local_time = local
        self.details.pack(fill="x")
        self.item_pager.show(self.item_page, more)
        self.select_item()

    def select_item(self):
        selection = self.items.selection()
        row, result = self.rows.get(selection[0], (None, None)) if selection else (None, None)
        self.item_export.state(["!disabled" if result else "disabled"])
        self.result.show(SimpleNamespace(**result) if result else None)
        context = json.loads(row["network_json"]) if row and row["network_json"] else {}
        lines = [f"{context['object_id']} · {context['protocol']}"] if context else []
        if context.get("sha256"):
            lines.append("SHA-256 " + context["sha256"])
        if context.get("reason"):
            lines.append("Причина извлечения · " + context["reason"])
        if fields := context.get("endpoints"):
            lines.append(f"TCP {fields['stream']} · кадры {fields['first_frame']}–{fields['last_frame']} · "
                         f"{display_time(fields['frame_time'], self.local_time)}")
            for title, key in (("Отправитель", "sender"), ("Получатель", "receiver")):
                if address := fields[key]:
                    lines.append(f"{title} · {address['ip']} · порт {address['port']}")
        self.context.configure(text="\n".join(lines))

    def export_filtered(self):
        self.owner.export_history(filters=self.filters)

    def export_item(self):
        selection = self.items.selection()
        if selection and len(self.ids) == 1 and self.rows[selection[0]][1] is not None:
            self.owner.export_history(Filters(ordinal=int(selection[0])), self.ids)
