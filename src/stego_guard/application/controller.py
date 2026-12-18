"""Connect the main-thread view to the serial executor."""

from pathlib import Path
from queue import Empty
from tkinter import filedialog, messagebox

from stego_guard.detector import AnalysisMode, Status

from .batch import BatchJob
from .batch_controller import BatchController
from .contracts import AnalysisJob, CompletedAnalysis, PreviewRequest
from .desktop_data import DesktopData
from .export import save_report
from .network.contracts import CaptureResult
from .network.controller import NetworkController, network_task
from .preview import current_stamp
from .services.batch_sources import BatchLoad
from .worker import Phase, Worker


class Controller:
    def __init__(self, root, view, worker=None, *, data_directory=None):
        self.root, self.window = root, view
        self.view = view.analysis
        self.path = self.preview = self.record = self.task = None
        self.discard = self.closing = self.stale = False
        self.defaults_pending = False
        self.data = DesktopData(self, data_directory) if data_directory is not None else None
        self.worker = worker if worker is not None else Worker(history=self.data.history if self.data else None)
        if worker is not None and self.data is not None:
            worker.history = self.data.history
        self.view.choose_button.configure(command=self.choose)
        self.view.run_button.configure(command=self.run)
        self.view.cancel_button.configure(command=self.cancel)
        for format, button in self.view.export_buttons.items():
            button.configure(command=lambda fmt=format: self.export(fmt))
        self.batch = BatchController(self, view.batch)
        self.network = NetworkController(self, view.network)
        self.network.refresh_tool()
        root.bind("<Control-o>", self.open_shortcut)
        root.bind("<Control-Return>", self.run_shortcut)
        root.bind("<Control-s>", self.export_shortcut)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(30, self.poll)
        self.source_timer = root.after(1000, self.check_source)
        self.sync()

    def open_shortcut(self, _):
        if self.window.page == "batch":
            self.batch.choose_files()
        elif self.window.page == "network":
            self.network.choose()
        else:
            self.window.show("analysis")
            self.choose()
        return "break"

    def run_shortcut(self, _):
        if self.window.page == "analysis":
            self.run()
        elif self.window.page == "batch":
            self.batch.run()
        elif self.window.page == "network":
            self.network.analyze()
        return "break"

    def choose(self):
        if self.task is not None or self.closing:
            return
        path = filedialog.askopenfilename(parent=self.root, title="Выберите изображение",
                                         filetypes=[("PNG и JPEG", "*.png *.jpg *.jpeg *.jpe"),
                                                    ("PNG", "*.png"), ("JPEG", "*.jpg *.jpeg *.jpe"),
                                                    ("Все файлы", "*.*")])
        if path and not self.closing:
            self.select(Path(path))

    def select(self, path):
        if self.task is not None or self.closing:
            return
        self.path = path.absolute()
        self.preview = self.record = None
        self.stale = False
        self.view.show_file(self.path.name, None, "Подготовка предпросмотра…")
        self.view.show_result(None)
        self.submit(PreviewRequest(self.path), "Ожидание предпросмотра…")

    def run(self):
        if self.preview is None or self.task is not None or self.closing or self.stale:
            return
        self.record = None
        self.view.show_result(None)
        self.submit(AnalysisJob(self.path, AnalysisMode(self.view.mode.get()), self.preview.stamp), "В очереди…")

    def submit(self, task, message):
        is_network_task = network_task(task)
        if self.data is None:
            self.worker.submit(task)
        else:
            self.worker.submit(task, settings=self.data.settings,
                               capture=self.network.capture if is_network_task else None)
        self.task = task
        self.discard = False
        if is_network_task:
            self.network.status(message)
        elif isinstance(task, (BatchJob, BatchLoad)):
            self.batch.status(message)
        else:
            self.view.status(message, busy=True)
        self.sync()

    def cancel(self):
        if not isinstance(self.task, AnalysisJob) or self.discard or self.closing:
            return
        self.discard = True
        if self.worker.cancel_pending(self.task.id):
            message = "Задание снято с очереди."
        else:
            message = "Ожидание отменено. Вычисление может ещё выполняться."
        self.view.status(message, busy=True)
        self.sync()

    def sync(self):
        idle = self.task is None and not self.closing
        self.view.controls(
            choose=idle, run=idle and self.preview is not None and not self.stale,
            cancel=isinstance(self.task, AnalysisJob) and not self.discard and not self.closing,
            export=idle and self.record is not None,
        )
        self.batch.sync()
        self.network.sync()

    def check_source(self):
        if self.closing:
            return
        if (self.task is None and self.preview is not None and not self.stale
                and current_stamp(self.path) != self.preview.stamp):
            self.mark_stale()
            self.sync()
        self.source_timer = self.root.after(1000, self.check_source)

    def mark_stale(self):
        self.stale = True
        self.record = None
        self.view.show_file(self.path.name, None, "Файл изменился. Выберите его снова.")
        self.view.show_result(None)
        self.view.status("Предпросмотр устарел")

    def poll(self):
        data = getattr(self, "data", None)
        if data:
            data.poll()
        try:
            for _ in range(40):
                event = self.worker.events.get_nowait()
                if not self.closing and self.task is not None and event.id == self.task.id:
                    if network_task(self.task):
                        self.network.handle(event)
                    elif isinstance(self.task, (BatchJob, BatchLoad)):
                        self.batch.handle(event)
                    else:
                        self.handle(event)
                    if data and event.phase in (Phase.FINISHED, Phase.CANCELLED):
                        if self.defaults_pending and self.task is None:
                            data.apply_defaults()
                            self.defaults_pending = False
                        data.refresh_visible()
                elif isinstance(event.payload, CaptureResult):
                    event.payload.close()
        except Empty:
            pass
        if (self.closing and self.worker.stopped and self.worker.events.empty()
                and (data is None or data.stop())):
            self.network.release()
            self.network.view.progress_state()
            self.view.status("Работа завершена")
            self.root.destroy()
            return
        if isinstance(self.task, BatchJob) and not self.closing and not network_task(self.task):
            self.batch.tick()
        self.root.after(30, self.poll)

    def handle(self, event):
        if event.phase == Phase.WAITING:
            return
        if event.phase == Phase.RUNNING:
            if not self.discard:
                message = "Идёт анализ…" if isinstance(self.task, AnalysisJob) else "Чтение изображения…"
                self.view.status(message, busy=True)
            return
        self.task = None
        if self.discard:
            self.view.status("Ожидание отменено. Исполнитель свободен.")
        elif isinstance(event.payload, CompletedAnalysis):
            self.record = event.payload
            result = self.record.result
            if result.error_code == "source_changed":
                self.mark_stale()
            self.view.show_result(result)
            message = {
                Status.ANALYSIS_ERROR: "Проверка завершилась ошибкой",
                Status.UNSUPPORTED: "Ядро отклонило файл",
            }.get(result.status, "Проверка завершена")
            self.view.status(message)
        elif event.payload is not None:
            self.preview = event.payload
            self.view.show_file(self.path.name, self.preview)
            self.view.status("Файл выбран")
        self.sync()

    def export(self, format):
        if self.record is None or self.closing:
            return
        record = self.record
        target = filedialog.asksaveasfilename(
            parent=self.root, title=f"Сохранить отчёт {format.upper()}", defaultextension=f".{format}",
            initialfile=f"{record.job.path.stem}_report.{format}", filetypes=[(format.upper(), f"*.{format}")],
        )
        if target and not self.closing:
            self.save(record, Path(target), format)

    def export_shortcut(self, _):
        format = self.data.settings.export_format if self.data else "json"
        if self.window.page == "analysis":
            self.export(format)
        elif self.window.page == "batch":
            self.batch.export(format)
        elif self.window.page == "network":
            self.network.export(format)
        elif self.data and self.window.page == "history":
            self.data.history_view.export_filtered()
        elif self.data and self.window.page == "statistics":
            self.data.export_history(filters=self.data.statistics_view.filters, summary_only=True)
        return "break"

    def save(self, record, target, format):
        try:
            if self.data:
                self.data.protect_storage(target)
            save_report(record, target, format)
        except (OSError, ValueError):
            messagebox.showerror("Ошибка сохранения", "Выберите доступный файл отчёта с другим именем.",
                                 parent=self.root)
        else:
            self.view.status(f"Отчёт {format.upper()} сохранён · {target.name}")

    def close(self):
        if not self.closing:
            self.closing = True
            self.root.after_cancel(self.source_timer)
            self.worker.shutdown()
            self.sync()
            self.view.status("Завершение работы…", busy=True)
