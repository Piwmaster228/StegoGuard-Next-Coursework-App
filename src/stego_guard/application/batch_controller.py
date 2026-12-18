"""Batch page actions driven by the application's shared worker events."""

from pathlib import Path
from time import perf_counter
from tkinter import filedialog, messagebox

from .batch import BatchFile, BatchJob, BatchResult, BatchState, MAX_BATCH_ITEMS, path_key, totals
from .batch_export import save_batch_report
from .services.batch_sources import BatchLoad, Discovery
from .worker import Phase


class BatchController:
    def __init__(self, owner, view):
        self.owner, self.view = owner, view
        self.items = []
        self.records = []
        self.result = None
        self.active_index = self.started = None
        self.stopping = False
        view.add_files.configure(command=self.choose_files)
        view.add_folder.configure(command=self.choose_folder)
        view.remove.configure(command=self.remove)
        view.clear.configure(command=self.clear)
        view.run.configure(command=self.run)
        view.stop.configure(command=self.stop)
        view.tree.bind("<<TreeviewSelect>>", lambda _: self.selection_changed())
        view.tree.bind("<Double-1>", self.reveal_details)
        for format, button in view.export_buttons.items():
            button.configure(command=lambda fmt=format: self.export(fmt))
        self.show_totals()

    @property
    def idle(self):
        return self.owner.task is None and not self.owner.closing

    def choose_files(self):
        if not self.idle:
            return
        paths = filedialog.askopenfilenames(
            parent=self.owner.root, title="Добавить изображения",
            filetypes=[("PNG и JPEG", "*.png *.jpg *.jpeg"), ("Все файлы", "*.*")],
        )
        if paths:
            self.add(paths=tuple(map(Path, paths)))

    def choose_folder(self):
        if not self.idle:
            return
        folder = filedialog.askdirectory(parent=self.owner.root, title="Выберите папку изображений")
        if folder:
            self.add(directory=Path(folder), recursive=self.view.recursive.get())

    def add(self, **source):
        if self.idle:
            request = BatchLoad(existing=frozenset(path_key(item.path) for item in self.items), **source)
            self.owner.submit(request, "Формируется список файлов…")

    def remove(self):
        if self.idle:
            selected = set(self.view.tree.selection())
            if selected:
                self.items = [item for index, item in enumerate(self.items) if str(index) not in selected]
                self.reset("Выбранные файлы удалены из списка")

    def clear(self):
        if self.idle:
            self.items.clear()
            self.reset("Список очищен")

    def reset(self, message):
        self.result = self.started = self.active_index = None
        self.records.clear()
        self.view.time.set("")
        self.view.reset_rows(self.items)
        self.status(message)
        self.show_totals()
        self.sync()

    def run(self):
        if self.idle and self.items:
            job = BatchJob(tuple(self.items), self.view.mode.get())
            self.reset("Пакет ожидает запуска")
            self.stopping = False
            self.owner.submit(job, "Пакет ожидает запуска")

    def stop(self):
        task = self.owner.task
        if (isinstance(task, BatchJob) and not self.owner.closing and
                self.owner.worker.stop_batch(task.id)):
            self.stopping = True
            current = f" · {self.items[self.active_index].path.name}" if self.active_index is not None else ""
            self.status(f"Остановка запрошена{current}")
            self.sync()

    def handle(self, event):
        payload = event.payload
        if event.phase == Phase.FINISHED:
            self.owner.task = None
            if isinstance(payload, Discovery):
                self.apply_discovery(payload)
            elif isinstance(payload, BatchResult):
                self.finish(payload)
            self.owner.sync()
        elif isinstance(payload, BatchFile):
            index = payload.index
            item = self.items[index]
            if payload.record is None:
                self.active_index = index
                self.view.put(index, item, "running")
                if not self.stopping:
                    self.status(f"Анализ {index + 1} из {len(self.items)} · {item.path.name}")
            else:
                self.active_index = None
                self.records.append(payload.record)
                self.view.put(index, item, payload.record.result.status, payload.record.result)
                self.show_totals()
            self.view.order_rows()
            self.selection_changed()
        elif event.phase == Phase.RUNNING and isinstance(self.owner.task, BatchJob):
            self.started = perf_counter()

    def apply_discovery(self, report):
        if report.items:
            self.items.extend(report.items)
            self.reset(f"Добавлено файлов: {len(report.items)}")
        else:
            self.status("Новых файлов для добавления нет")
        notices = []
        if report.limited:
            notices.append(f"Предел {MAX_BATCH_ITEMS} файлов. Остальные файлы не добавлены.")
        if report.duplicates:
            notices.append(f"Повторных путей: {report.duplicates}.")
        if report.redirects:
            notices.append(f"Пропущено точек перенаправления: {report.redirects}.")
        if report.errors:
            notices.append(f"Ошибок доступа или типа файла: {report.errors}.")
            notices.extend(report.notes)
            if report.errors > len(report.notes):
                notices.append("Показаны первые 20 ошибок.")
        if notices:
            self.view.state.set(self.view.state.get() + "\n" + "\n".join(notices))
            self.owner.window.footer.set(notices[0])

    def finish(self, result):
        self.result = result
        self.active_index = None
        self.records = list(result.records)
        for index in range(len(self.records), len(self.items)):
            self.view.put(index, self.items[index], "unchecked")
        self.view.order_rows()
        status = {
            BatchState.COMPLETED: "Пакет завершён",
            BatchState.STOPPED: "Пакет остановлен · частичный отчёт доступен",
            BatchState.FAILED: f"Техническая ошибка задания · {result.error}",
        }[result.state]
        self.status(status)
        self.tick()
        self.show_totals()
        self.selection_changed()

    def show_totals(self):
        self.view.show_totals(totals(len(self.items), self.records), final=self.result is not None)

    def status(self, text):
        self.view.state.set(text)
        self.owner.window.footer.set(text)

    def tick(self):
        if self.result is not None:
            seconds = self.result.elapsed_ms / 1000
        elif self.started is not None:
            seconds = perf_counter() - self.started
        else:
            return
        progress = len(self.records) / len(self.items) if self.items else 0
        text = f"Проверено {progress:.1%}  ·  Прошло {seconds:.1f} с"
        if text != self.view.time.get():
            self.view.time.set(text)

    def selection_changed(self):
        selected = self.view.tree.selection()
        index = int(selected[0]) if len(selected) == 1 else len(self.records)
        self.view.show_detail(self.records[index] if index < len(self.records) else None)
        self.sync()

    def reveal_details(self, _event=None):
        if self.view.active_record is not None:
            self.view.reveal_details()

    def sync(self):
        self.view.enable(
            idle=self.idle, has_items=bool(self.items), has_result=self.result is not None,
            can_remove=bool(self.view.tree.selection()),
            can_stop=isinstance(self.owner.task, BatchJob) and not self.stopping and not self.owner.closing,
        )

    def export(self, format):
        if not self.idle or self.result is None:
            return
        result = self.result
        target = filedialog.asksaveasfilename(
            parent=self.owner.root, title=f"Сохранить пакетный отчёт {format.upper()}",
            defaultextension=f".{format}", initialfile=f"stegoguard_batch.{format}",
            filetypes=[(format.upper(), f"*.{format}")],
        )
        if target and self.idle:
            self.save(result, Path(target), format)

    def save(self, result, target, format):
        try:
            if self.owner.data:
                self.owner.data.protect_storage(target)
            save_batch_report(result, target, format)
        except (OSError, ValueError):
            messagebox.showerror("Ошибка сохранения", "Выберите доступный файл отчёта с другим именем.",
                                 parent=self.owner.root)
        else:
            self.owner.window.footer.set(f"Пакетный отчёт {format.upper()} сохранён · {target.name}")
