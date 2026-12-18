"""Main-thread coordination for history, settings and reports."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from time import monotonic
from tkinter import filedialog, messagebox

from .export import protect_sources
from .network import tshark
from .network.contracts import CaptureError
from .storage.history import History
from .storage.repository import ActiveJobError, Filters
from .storage.reporting import save_history
from .storage.settings import SettingsStore
from .views.history_view import HistoryView
from .views.settings_view import SettingsView
from .views.statistics_view import StatisticsView


def probe_tshark():
    path = tshark.locate()
    if path is None:
        return None, None
    try:
        with TemporaryDirectory(prefix="stegoguard-tshark-check-") as directory:
            return path, tshark.version(path, Path(directory), monotonic() + 5, lambda: False)
    except (OSError, CaptureError):
        return path, None


class DesktopData:
    def __init__(self, controller, directory):
        self.controller = controller
        self.window, self.root = controller.window, controller.root
        self.store = SettingsStore(directory / "settings.json")
        self.settings, invalid = self.store.load()
        self.history = History(directory / "history.sqlite3")
        self.tools = ThreadPoolExecutor(max_workers=1, thread_name_prefix="StegoGuard tools")
        self.callbacks = []
        self.pending_probe = False
        self.storage_stop = self.tools_stop = None
        self.history_view = HistoryView(self.window.body, self)
        self.statistics_view = StatisticsView(self.window.body, self)
        self.settings_view = SettingsView(self.window.body, self)
        self.window.pages.update(history=self.history_view, statistics=self.statistics_view,
                                 settings=self.settings_view)
        for key in ("history", "statistics", "settings"):
            self.window.buttons[key].state(["!disabled"])
        self.apply_defaults()
        if invalid:
            self.settings_view.notice.set("Файл настроек недоступен или повреждён. Загружены значения по умолчанию.")

    def apply_defaults(self):
        for view in (self.window.analysis, self.window.batch, self.window.network):
            view.mode.set(self.settings.default_mode)
        self.window.batch.recursive.set(self.settings.recursive)

    def save_settings(self, settings):
        try:
            self.store.save(settings)
        except (OSError, ValueError):
            self.settings_view.notice.set("Не удалось сохранить настройки.")
            return
        self.settings = settings
        self.settings_view.load(settings)
        if self.controller.task is None:
            self.apply_defaults()
        else:
            self.controller.defaults_pending = True
        self.settings_view.notice.set("Настройки сохранены.")

    def refresh_visible(self):
        if self.window.page == "history":
            self.history_view.refresh()
        elif self.window.page == "statistics":
            self.statistics_view.refresh()

    def storage_call(self, action, *args, done, failed=None, **kwargs):
        if not self.controller.closing:
            future = self.history.submit(action, *args, **kwargs)
            self.callbacks.append((future, done, failed))

    def poll(self):
        if not self.controller.closing:
            try:
                self.history.errors.get_nowait()
            except Empty:
                pass
            else:
                self.window.data_notice.set("Ошибка SQLite. Текущий результат доступен для обычного экспорта.")
        requests, self.callbacks = self.callbacks, []
        for future, done, failed in requests:
            if self.controller.closing:
                break
            if not future.done():
                self.callbacks.append((future, done, failed))
                continue
            try:
                value = future.result()
            except Exception as exc:
                if failed is None:
                    self.window.data_notice.set("Операция с локальными данными не выполнена.")
                else:
                    failed(exc)
            else:
                done(value)

    def delete_history(self, ids=()):
        if self.controller.task is not None or self.controller.closing:
            self.window.data_notice.set("Удаление истории доступно после завершения текущего задания.")
            return
        prompt = f"Удалить выбранные задания ({len(ids)}) и сохранённые результаты?" if ids else (
            "Удалить все задания и сохранённые результаты из истории?")
        if messagebox.askyesno("Удаление истории", prompt, parent=self.root, default=messagebox.NO):
            self.storage_call(self.history.repository.delete, ids, done=self.deleted, failed=self.delete_failed)

    def deleted(self, count):
        self.window.data_notice.set(f"Удалено заданий из истории · {count}")
        self.history_view.job_page = 0
        self.refresh_visible()

    def delete_failed(self, error):
        if isinstance(error, ActiveJobError):
            self.window.data_notice.set("Выбранные записи включают активное задание.")
        else:
            self.window.data_notice.set("Удаление не выполнено. Проверьте доступ к базе истории.")

    def report_endpoints(self):
        return self.settings.offer_endpoints and messagebox.askyesno(
            "Сетевые метаданные", "Включить доступные IP-адреса, порты, потоки, кадры и время передачи?",
            parent=self.root, default=messagebox.NO,
        )

    def protect_storage(self, target):
        database = self.history.repository.path
        protect_sources(target, (self.store.path, database, database.with_suffix(".lock"),
                                 *(database.with_name(database.name + suffix)
                                   for suffix in ("-wal", "-shm", "-journal"))))

    def export_history(self, filters=Filters(), ids=(), *, summary_only=False):
        format = self.settings.export_format
        name = "stegoguard_statistics" if summary_only else "stegoguard_history"
        types = (format, *(item for item in ("json", "csv", "txt") if item != format))
        chosen = filedialog.asksaveasfilename(
            parent=self.root, title="Сохранить сводный отчёт", defaultextension=f".{format}",
            initialfile=f"{name}.{format}", filetypes=[(item.upper(), f"*.{item}") for item in types],
        )
        if chosen:
            target = Path(chosen)
            endpoints = not summary_only and self.report_endpoints()
            self.storage_call(
                save_history, self.history.repository, target, target.suffix.lower().lstrip("."),
                filters=filters, ids=ids, summary_only=summary_only, endpoints=endpoints,
                local=self.settings.time_display == "local",
                done=lambda _: self.window.data_notice.set(f"Сводный отчёт сохранён · {target.name}"),
                failed=lambda _: self.window.data_notice.set("Экспорт не выполнен. Проверьте имя и доступ к файлу."),
            )

    def probe_tool(self):
        if self.pending_probe or self.controller.closing:
            return
        self.pending_probe = True
        self.settings_view.probe_button.state(["disabled"])
        self.settings_view.tool.configure(text="Проверка TShark…")
        self.callbacks.append((self.tools.submit(probe_tshark), self.show_tool, lambda _: self.show_tool((None, None))))

    def show_tool(self, result):
        self.pending_probe = False
        self.settings_view.probe_button.state(["!disabled"])
        path, version = result
        if version:
            text = f"TShark {version} · доступен\n{path}"
        elif path:
            text = f"TShark найден, проверка версии завершилась ошибкой.\n{path}"
        else:
            text = ("TShark не найден. Установите компонент TShark из Wireshark "
                    "или добавьте каталог установленного инструмента в PATH.")
        self.settings_view.tool.configure(text=text)

    def stop(self):
        if self.storage_stop is None:
            self.storage_stop = self.history.shutdown()
            self.tools_stop = self.tools.submit(lambda: None)
            self.tools.shutdown(wait=False)
        return self.storage_stop.done() and self.tools_stop.done()
