"""Single-image selection, preview, controls and result."""

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from .result_card import ResultCard
from .style import BG, BORDER, CARD, MUTED, WELL, card, label, line


class ImagePreview(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, background=WELL, height=225, width=1, highlightthickness=1,
                         highlightbackground=BORDER)
        self.image = self.photo = None
        self.message = "Выберите PNG или JPEG"
        self.bind("<Configure>", self.draw)

    def show(self, image, message):
        self.image, self.message = image, message
        self.draw()

    def draw(self, _=None):
        width, height = self.winfo_width(), self.winfo_height()
        self.delete("all")
        self.photo = None
        if self.image is not None:
            display_image = self.image.copy()
            display_image.thumbnail((max(1, width - 18), max(1, height - 18)), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(display_image, master=self)
            self.create_image(width / 2, height / 2, image=self.photo)
        else:
            self.create_text(width / 2, height / 2, text=self.message, fill=MUTED, justify="center",
                             width=max(1, width - 32))


class AnalysisView(tk.Frame):
    def __init__(self, parent, footer):
        super().__init__(parent, bg=BG)
        self.footer = footer
        self.mode = tk.StringVar(self, "standard")
        self.left = tk.Frame(self, bg=BG)
        self.right = card(self)
        self.columns = None
        self.bind("<Configure>", self.layout)
        self._file()
        self._controls()
        self._result()

    def layout(self, event):
        columns = 2 if event.width >= 715 else 1
        if self.columns == columns:
            return
        self.columns = columns
        self.grid_columnconfigure(0, weight=1, uniform="analysis")
        self.grid_columnconfigure(1, weight=int(columns == 2), uniform="analysis" if columns == 2 else "")
        self.left.grid(row=0, column=0, sticky="new", padx=(0, 8 if columns == 2 else 0))
        self.right.grid(row=0 if columns == 2 else 1, column=columns - 1, sticky="new",
                        padx=(8 if columns == 2 else 0, 0), pady=(0 if columns == 2 else 14, 0))

    def _file(self):
        container = card(self.left)
        container.pack(fill="x", pady=(0, 14))
        bar = tk.Frame(container, bg=CARD)
        bar.pack(fill="x", pady=(0, 10))
        label(bar, "Исходное изображение", size=13, bold=True).pack(side="left", fill="x", expand=True)
        self.choose_button = ttk.Button(bar, text="Выбрать файл")
        self.choose_button.pack(side="right")
        self.preview = ImagePreview(container)
        self.preview.pack(fill="x")
        self.file_name = label(container, "Файл не выбран", bold=True, wrap=True)
        self.file_name.pack(fill="x", pady=(10, 4))
        self.file_info = label(container, "До 32 МиБ · до 16 000 000 пикселей", fg=MUTED, wrap=True)
        self.file_info.pack(fill="x")

    def _controls(self):
        panel = card(self.left)
        panel.pack(fill="x")
        label(panel, "Режим анализа", size=13, bold=True).pack(fill="x")
        modes = tk.Frame(panel, bg=CARD)
        modes.pack(fill="x", pady=(5, 4))
        self.radios = []
        for title in ("Standard", "Research"):
            radio = ttk.Radiobutton(modes, text=title, value=title.lower(), variable=self.mode,
                                    style="Mode.TRadiobutton")
            radio.pack(side="left", padx=(0, 17))
            self.radios.append(radio)
        label(panel, "Strict · рабочая точка недоступна", fg=MUTED, wrap=True).pack(fill="x")
        line(panel)
        actions = tk.Frame(panel, bg=CARD)
        actions.pack(fill="x", pady=(0, 5))
        self.run_button = ttk.Button(actions, text="Анализировать", style="Accent.TButton")
        self.run_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="Отменить ожидание")
        self.cancel_button.pack(side="left", padx=(8, 0))
        self.progress = ttk.Progressbar(panel, mode="indeterminate", takefocus=False)

    def _result(self):
        self.result_card = ResultCard(self.right)
        self.result_card.pack(fill="x")
        self.result_status = self.result_card.status
        self.export_buttons = {}
        for format in ("json", "csv", "txt"):
            button = ttk.Button(self.result_card.actions, text=f"Сохранить {format.upper()}")
            button.pack(side="left", padx=(0, 7))
            self.export_buttons[format] = button

    def show_file(self, name, preview, message=""):
        self.file_name.configure(text=name)
        self.choose_button.configure(text="Заменить файл")
        if preview is None:
            self.preview.show(None, message)
            self.file_info.configure(text="До 32 МиБ · до 16 000 000 пикселей")
            return
        info = []
        if preview.size:
            info.extend((preview.format, f"{preview.size[0]} × {preview.size[1]} px", preview.mode))
        if preview.stamp:
            info.append(f"{preview.stamp.size:,} байт".replace(",", " "))
        self.file_info.configure(text=" · ".join(info + list(preview.details)) or "Параметры недоступны")
        self.preview.show(preview.image, preview.error)

    def status(self, message, busy=False):
        self.footer.set(message)
        if busy:
            self.progress.pack(fill="x", pady=(6, 0))
            self.progress.start(14)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def controls(self, *, choose, run, cancel, export):
        for button, enabled in ((self.choose_button, choose), (self.run_button, run),
                                (self.cancel_button, cancel), *((radio, choose) for radio in self.radios),
                                *((button, export) for button in self.export_buttons.values())):
            button.state(["!disabled" if enabled else "disabled"])

    def show_result(self, result):
        self.result_card.show(result)
