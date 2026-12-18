"""Descriptive statistics over saved jobs."""

from collections import Counter
import tkinter as tk
from tkinter import ttk

from ..storage.repository import Filters
from ..storage.statistics import load_statistics
from .history_view import KINDS, PeriodFields, SHORT_STATUS, duration
from .style import BG, BLUE, CARD, MUTED, TEXT, WELL, card, label


def coarsen_dates(series):
    for length in (10, 7, 4):
        grouped = Counter()
        for day, value in series.items():
            grouped[day[:length]] += value
        if len(grouped) <= 16:
            break
    return dict(grouped)


class BarChart(tk.Canvas):
    def __init__(self, parent, title, labels=None):
        super().__init__(parent, bg=WELL, highlightthickness=0, width=260, height=152)
        self.title, self.labels, self.values = title, labels or {}, {}
        self.bind("<Configure>", lambda _: self.draw())

    def draw(self):
        self.delete("all")
        width = self.winfo_width()
        self.create_text(10, 12, text=self.title, fill=TEXT, anchor="nw", font=("Segoe UI", 10, "bold"))
        if not any(self.values.values()):
            self.create_text(10, 43, text="Нет проверок", fill=MUTED, anchor="nw")
            return
        maximum = max(self.values.values())
        row_height = 22
        height = 37 + row_height * len(self.values)
        if int(self.cget("height")) != height:
            self.configure(height=height)
        bar_x = max(99, min(160, width * .50))
        bar_width = max(0, width - bar_x - 49)
        for index, (key, value) in enumerate(self.values.items()):
            y = 33 + row_height * index
            text = self.labels.get(key, str(key or "—"))
            self.create_text(10, y + 7, text=text, fill=MUTED, anchor="w", font=("Segoe UI", 8))
            self.create_rectangle(bar_x, y, bar_x + bar_width * value / maximum, y + 14, fill=BLUE, width=0)
            self.create_text(width - 9, y + 7, text=f"{value:,}".replace(",", " "), fill=TEXT, anchor="e")

    def show(self, values):
        self.values = values
        if not any(values.values()):
            self.configure(height=65)
        self.draw()


class StatisticsView(tk.Frame):
    def __init__(self, parent, owner):
        super().__init__(parent, bg=BG)
        self.owner, self.query = owner, 0
        self.filters = Filters()
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        self.period = PeriodFields(bar)
        self.period.pack(side="left")
        ttk.Button(bar, text="Обновить", style="Accent.TButton", command=self.refresh).pack(side="left", padx=5)
        ttk.Button(self, text="Экспорт статистики",
                   command=lambda: owner.export_history(filters=self.filters, summary_only=True)).pack(anchor="w", pady=5)
        self.notice = label(self, bg=BG, fg=MUTED, wrap=True)
        self.notice.pack(fill="x", pady=(3, 5))
        self.tiles = ttk.Frame(self)
        self.tiles.pack(fill="x")
        self.metrics = {}
        keys = {"jobs": "Задания", "completed": "Завершённые проверки",
                **SHORT_STATUS, "unchecked": "Не проверено"}
        for n, (key, title) in enumerate(keys.items()):
            tile = card(self.tiles)
            row, col = divmod(n, 4)
            self.tiles.columnconfigure(col, weight=1, uniform="stats")
            tile.grid(row=row, column=col, sticky="nsew", padx=(0, 5), pady=(0, 5))
            self.metrics[key] = label(tile, "—", size=19, bold=True, fg=BLUE)
            self.metrics[key].pack(fill="x")
            label(tile, title, size=9, fg=MUTED, wrap=True).pack(fill="x")
        self.coverage = label(self, bg=BG, fg=MUTED, wrap=True)
        self.coverage.pack(fill="x", pady=5)
        chart_panel = tk.Frame(self, bg=CARD)
        chart_panel.pack(fill="x", pady=(4, 10))
        self.charts = {}
        for n, (key, title, labels) in enumerate((
            ("statuses", "Статусы Detector", SHORT_STATUS),
            ("dates", "Проверки по датам завершения", {}),
            ("formats", "Форматы изображений", {"other": "Прочие / неизвестно"}),
            ("sources", "Источники", KINDS),
            ("modes", "Режимы анализа", {"standard": "Standard", "research": "Research"}),
            ("models", "Модели", {"none": "Без модели"}),
        )):
            row, col = divmod(n, 2)
            chart_panel.columnconfigure(col, weight=1, uniform="charts")
            chart = BarChart(chart_panel, title, labels)
            chart.grid(row=row, column=col, sticky="new", padx=4, pady=4)
            self.charts[key] = chart

    def refresh(self):
        if self.owner.history is None:
            return
        try:
            start, end = self.period.bounds()
        except (ValueError, OverflowError):
            self.notice.configure(text="Введите начало и конец периода в формате ГГГГ-ММ-ДД.")
            return
        self.filters = Filters(start=start, end=end)
        self.query += 1
        query = self.query
        self.notice.configure(text="Расчёт статистики…")
        self.owner.storage_call(load_statistics, self.owner.history.repository, self.filters,
                                local=self.owner.settings.time_display == "local",
                                done=lambda data: self.show(data) if self.query == query else None,
                                failed=lambda _: self.notice.configure(text="Статистика недоступна.")
                                if self.query == query else None)

    def show(self, data):
        distributions = data["distributions"]
        values = data | distributions["statuses"]
        for key, widget in self.metrics.items():
            widget.configure(text=values[key])
        self.notice.configure(text=(
            "Срабатывания Detector отражают результат проверок. Метрики качества требуют истинной разметки."
            if data["jobs"] else "За выбранный период сохранённых заданий нет."
        ))

        def ratio(key):
            value = data[key]
            return "—" if value is None else f"{value:.1%}"

        self.coverage.configure(text=(
            f"Бинарные решения {ratio('binary_coverage')} · Скоры {ratio('score_coverage')} · "
            f"Знаменатель покрытия {data['selected']} выбранных элементов\n"
            f"Среднее время ядра {duration(data['average_core_ms'])} по {data['timed']} результатам · "
            f"Суммарное время ядра {duration(data['total_core_ms'])}\n"
            f"Остановлено заданий {data['stopped']} · Ошибок заданий {data['failed_jobs']} · "
            f"Ошибок извлечения {data['extraction_errors']} · Не выбрано {data['not_selected']}"
        ))
        for key, chart in self.charts.items():
            series = distributions[key]
            chart.show(coarsen_dates(series) if key == "dates" else series)
