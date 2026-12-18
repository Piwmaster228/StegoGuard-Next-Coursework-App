"""Local settings and tools view."""

from dataclasses import asdict
import tkinter as tk
from tkinter import ttk

from ..storage.settings import Settings
from .style import BG, MUTED, card, label


class SettingsView(tk.Frame):
    def __init__(self, parent, owner):
        super().__init__(parent, bg=BG)
        self.owner = owner
        self.variables = {}
        self.notice = tk.StringVar(self)
        panel = self.section("Анализ")
        self.choice(panel, "Режим по умолчанию", "default_mode", ("Standard", "Research"))
        self.toggle(panel, "Включать вложенные папки по умолчанию", "recursive")
        panel = self.section("История")
        self.toggle(panel, "Сохранять историю новых заданий", "history_enabled")
        self.toggle(panel, "Сохранять IP, порты, потоки, кадры и время передачи", "store_endpoints")
        label(panel, str(owner.history.repository.path), fg=MUTED, size=9, wrap=True).pack(fill="x", pady=4)
        ttk.Button(panel, text="Очистить историю…", command=owner.delete_history).pack(anchor="w", pady=(3, 0))
        panel = self.section("Отчёты и время")
        self.choice(panel, "Предпочтительный формат", "export_format", ("JSON", "CSV", "TXT"))
        self.choice(panel, "Отображение времени", "time_display", ("Местное", "UTC"))
        self.toggle(panel, "Предлагать включение сетевых метаданных при экспорте", "offer_endpoints")
        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(0, 5))
        ttk.Button(actions, text="Сохранить настройки", style="Accent.TButton",
                   command=self.save).pack(side="left", padx=(0, 5))
        ttk.Button(actions, text="Восстановить по умолчанию",
                   command=lambda: self.save(Settings())).pack(side="left")
        label(self, bg=BG, fg=MUTED, textvariable=self.notice, wrap=True).pack(fill="x")
        panel = self.section("TShark")
        self.tool = label(panel, "Проверка доступности ещё не запущена.", wrap=True, fg=MUTED)
        self.tool.pack(fill="x")
        self.probe_button = ttk.Button(panel, text="Проверить TShark", command=owner.probe_tool)
        self.probe_button.pack(anchor="w", pady=(6, 0))
        self.load(owner.settings)
        self.opened = False

    def refresh(self):
        if not self.opened:
            self.opened = True
            self.owner.probe_tool()

    def section(self, title):
        panel = card(self)
        panel.pack(fill="x", pady=(0, 7))
        label(panel, title, size=12, bold=True).pack(fill="x", pady=(0, 3))
        return panel

    def choice(self, parent, title, key, values):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=title, width=28).pack(side="left")
        variable = tk.StringVar(self)
        self.variables[key] = variable
        ttk.Combobox(row, textvariable=variable, values=values, state="readonly", width=13).pack(side="left")

    def toggle(self, parent, title, key):
        variable = tk.BooleanVar(self)
        self.variables[key] = variable
        ttk.Checkbutton(parent, text=title, variable=variable, style="Mode.TCheckbutton").pack(anchor="w")

    def load(self, settings):
        for key, value in asdict(settings).items():
            if key == "time_display":
                value = "Местное" if value == "local" else "UTC"
            elif key == "default_mode":
                value = value.title()
            elif key == "export_format":
                value = value.upper()
            self.variables[key].set(value)

    def save(self, settings=None):
        if settings is None:
            values = {key: variable.get() for key, variable in self.variables.items()}
            values["default_mode"] = values["default_mode"].lower()
            values["export_format"] = values["export_format"].lower()
            values["time_display"] = "utc" if values["time_display"] == "UTC" else "local"
            settings = Settings(**values)
        self.owner.save_settings(settings)
