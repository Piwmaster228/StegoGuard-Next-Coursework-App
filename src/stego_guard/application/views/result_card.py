"""Reusable presentation of one frozen Detector result."""

import tkinter as tk

from ..export import STATUS_TEXT, display, interpretation, model_limits, reason_for, result_rows
from .style import BLUE, CARD, MUTED, WELL, label, line


STATUS_COLORS = {
    "suspicious": "#FBCB7A", "not_detected": "#86E1D2", "insufficient_domain_support": BLUE,
    "unsupported": "#FBCB7A", "analysis_error": "#FDA4AF",
}


class ResultCard(tk.Frame):
    def __init__(self, parent, *, empty_note="Выберите изображение и запустите анализ."):
        super().__init__(parent, bg=CARD)
        self.empty_note = empty_note
        self.title = label(self, "Результат проверки", size=13, bold=True, wrap=True)
        self.title.pack(fill="x", pady=(0, 10))
        panel = tk.Frame(self, bg=WELL, padx=12, pady=10)
        panel.pack(fill="x")
        self.status = label(panel, bg=WELL, size=14, bold=True, wrap=True)
        self.status.pack(fill="x")
        self.note = label(panel, bg=WELL, fg=MUTED, wrap=True)
        self.note.pack(fill="x", pady=(5, 0))
        self.actions = tk.Frame(self, bg=CARD)
        self.actions.pack(fill="x", pady=(9, 0))
        line(self)
        self.metrics = tk.Frame(self, bg=CARD)
        self.metrics.pack(fill="x")
        self.metrics.columnconfigure(1, weight=1)
        self.show(None)

    def show(self, result):
        for child in self.metrics.winfo_children():
            child.destroy()
        if result is None:
            self.status.configure(text="Результата пока нет", fg=MUTED)
            self.note.configure(text=self.empty_note)
            return
        self.status.configure(text=STATUS_TEXT[result.status], fg=STATUS_COLORS[result.status])
        notes = interpretation(result)
        reason = reason_for(result)
        if reason:
            code = result.support_reason
            notes.insert(0, f"{reason} ({code})" if code and code != reason else reason)
        elif len(notes) > 1:
            notes.reverse()
        self.note.configure(text="\n".join(notes))
        rows = result_rows(result)
        for index, (title, value) in enumerate(rows):
            label(self.metrics, title, size=9, fg=MUTED).grid(row=index, column=0, sticky="nw", padx=(0, 9), pady=2)
            label(self.metrics, display(value), size=9, wrap=True).grid(row=index, column=1, sticky="ew", pady=2)
        if result.limitations:
            label(self.metrics, "Ограничения модели\n" + "\n".join(model_limits(result)), fg=MUTED, size=9,
                  wrap=True).grid(row=len(rows), column=0, columnspan=2, sticky="ew", pady=(10, 0))
