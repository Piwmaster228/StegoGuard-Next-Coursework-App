"""Network page coordination through the shared application executor."""

from pathlib import Path
from tkinter import filedialog, messagebox

from ..batch import BatchFile, BatchItem, BatchJob, BatchResult, BatchState, totals
from ..contracts import SourceContext, SourceKind
from .contracts import CaptureRequest, CaptureResult, ObjectState
from .reporting import NO_IMAGES, save_report
from .tshark import locate


def network_task(task):
    return isinstance(task, CaptureRequest) or (
        isinstance(task, BatchJob) and task.source.kind == SourceKind.CAPTURE
    )


class NetworkController:
    def __init__(self, owner, view):
        self.owner, self.view = owner, view
        self.path = self.capture = self.batch = None
        self.objects, self.records = {}, {}
        self.selected_items = ()
        self.stopping = False
        view.choose.configure(command=self.choose)
        view.extract.configure(command=self.extract)
        view.stop.configure(command=self.stop)
        view.all.configure(command=self.analyze)
        view.selected.configure(command=lambda: self.analyze(selected_only=True))
        view.tree.bind("<<TreeviewSelect>>", lambda _: self.selection_changed())
        view.tree.bind("<Double-1>", lambda _: self.view.reveal())
        for format, button in view.export_buttons.items():
            button.configure(command=lambda fmt=format: self.export(fmt))

    @property
    def idle(self):
        return self.owner.task is None and not self.owner.closing

    def refresh_tool(self):
        if self.capture is not None and self.capture.version:
            text = f"TShark {self.capture.version} · чтение сохранённого дампа"
        elif locate() is not None:
            text = "TShark найден · версия проверяется при извлечении"
        else:
            text = "TShark не найден · нужен локальный компонент Wireshark"
        self.view.tool.set(text)

    def choose(self):
        if self.idle:
            chosen = filedialog.askopenfilename(
                parent=self.owner.root, title="Выберите сетевой дамп",
                filetypes=[("PCAP и PCAPNG", "*.pcap *.pcapng"), ("Все файлы", "*.*")],
            )
            if chosen and self.idle:
                self.select(Path(chosen))

    def select(self, path):
        if not self.idle:
            return
        self.reset()
        self.path = path.absolute()
        try:
            size = f" · {self.path.stat().st_size:,} байт".replace(",", " ")
        except OSError:
            size = ""
        self.view.capture.set(self.path.name + size)
        self.status("Дамп выбран")
        self.refresh_tool()
        self.sync()

    def reset(self):
        self.release()
        self.batch = None
        self.records.clear()
        self.selected_items = ()
        self.objects.clear()
        self.view.tree.delete(*self.view.tree.get_children())
        self.view.show_detail(None)
        self.view.counters.set("")
        self.view.capture_hash.set("")
        self.view.progress_state()

    def release(self):
        if self.capture is not None:
            self.capture.close()
            self.capture = None

    def extract(self):
        if self.idle and self.path is not None:
            self.reset()
            self.stopping = False
            self.owner.submit(CaptureRequest(self.path), "Чтение дампа и извлечение HTTP-объектов…")
            self.view.progress_state(extracting=True)

    def admitted(self, selected_only):
        selected = set(self.view.tree.selection()) if selected_only else self.objects
        return tuple(item for key, item in self.objects.items() if key in selected and item.path is not None)

    def analyze(self, selected_only=False):
        if not self.idle:
            return
        items = self.admitted(selected_only)
        if not items:
            return
        self.selected_items = items
        self.records.clear()
        self.batch = None
        capture_id = self.capture.info.sha256
        job = BatchJob(
            tuple(BatchItem(item.path, item.stamp, source=SourceContext(
                SourceKind.CAPTURE, capture_id=capture_id, flow_id=str(item.stream),
                protocol=item.protocol, transferred_at=item.frame_time,
            )) for item in items),
            self.view.mode.get(), source=SourceContext(SourceKind.CAPTURE, capture_id=capture_id),
        )
        self.stopping = False
        selected = {item.id for item in items}
        for item in self.objects.values():
            self.view.row(item, label_text=("Ожидает" if item.id in selected else "Не выбран") if item.path else None)
        self.selection_changed()
        self.show_counts()
        self.view.progress_state(total=len(items))
        self.owner.submit(job, "Пакет изображений ожидает анализа")

    def stop(self):
        task = self.owner.task
        if not network_task(task) or self.owner.closing:
            return
        if isinstance(task, CaptureRequest):
            requested = self.owner.worker.stop_capture(task.id)
        else:
            requested = self.owner.worker.stop_batch(task.id)
        if requested:
            self.stopping = True
            self.status("Остановка запрошена")
            self.sync()

    def handle(self, event):
        payload = event.payload
        if isinstance(payload, CaptureResult):
            self.owner.task = None
            self.finish_capture(payload)
        elif isinstance(payload, BatchFile):
            item = self.selected_items[payload.index]
            if payload.record is None:
                if not self.stopping:
                    self.status(f"Анализ {payload.index + 1} из {len(self.selected_items)} · {item.name}")
                self.view.row(item, label_text="Анализ")
            else:
                result = payload.record.result
                self.records[item.id] = payload.record
                self.view.row(item, result)
                self.show_counts()
                self.view.progress_state(done=len(self.records), total=len(self.selected_items))
                if item.id in self.view.tree.selection():
                    self.selection_changed()
        elif isinstance(payload, BatchResult):
            self.owner.task = None
            self.batch = payload
            for item in self.selected_items[len(payload.records):]:
                self.view.row(item, label_text="Не проверен")
            state = {BatchState.COMPLETED: "Стегоанализ завершён", BatchState.STOPPED: "Стегоанализ остановлен",
                     BatchState.FAILED: "Ошибка задания"}[payload.state]
            self.status(state + (f" · {payload.error}" if payload.error else ""))
            self.owner.sync()

    def finish_capture(self, result):
        self.capture = result
        info = result.info
        self.objects = {item.id: item for item in result.objects if item.candidate or
                        item.state in (ObjectState.INCOMPLETE, ObjectState.UNCONFIRMED)}
        for item in self.objects.values():
            self.view.row(item)
        self.view.progress_state()
        self.refresh_tool()
        fields = [info.name, info.format or "Формат неизвестен"]
        if info.size is not None:
            fields.append(f"{info.size:,} байт".replace(",", " "))
        if info.packets is not None:
            fields.append(f"Кадров: {info.packets}")
        if info.first_time and info.last_time:
            fields.append(f"{info.first_time:%d.%m.%Y %H:%M:%S}–{info.last_time:%d.%m.%Y %H:%M:%S} UTC")
        self.view.capture.set(" · ".join(fields))
        if info.sha256:
            self.view.capture_hash.set(f"SHA-256 {info.sha256}")
        if result.error:
            self.status(result.error)
        elif not self.admitted(False):
            self.status(NO_IMAGES)
        else:
            self.status("Извлечение завершено")
        self.show_counts()
        self.owner.sync()

    def status(self, text):
        self.view.status.set(text)
        self.owner.window.footer.set(text)

    def show_counts(self):
        if self.capture is None:
            return
        objects = self.capture.objects
        count = totals(len(self.selected_items), tuple(self.records.values()))
        statuses = count["statuses"]
        admitted = sum(item.path is not None for item in objects)
        read_status = (
            f"HTTP {len(objects)} · Кандидатов {sum(item.candidate for item in objects)} · Допущено {admitted} · "
            f"Неполных {sum(item.state == ObjectState.INCOMPLETE for item in objects)} · "
            f"Не подтверждены {sum(item.state == ObjectState.UNCONFIRMED for item in objects)} · "
            f"Отклонено {sum(item.state == ObjectState.REJECTED for item in objects)}"
        )
        percent = f" ({count['completed'] / count['total']:.1%})" if count["total"] else ""
        analyzed = (
            f"Проверено {count['completed']} из {count['total']}{percent} · Решений {count['binary_decisions']} · "
            f"Признаки {statuses['suspicious']} · Нет срабатывания {statuses['not_detected']} · "
            f"Без решения {statuses['insufficient_domain_support']} · "
            f"Не поддерживается {statuses['unsupported']} · Ошибки {statuses['analysis_error']}"
        )
        quality = (f"Не выбрано {admitted - count['total']} · Не проверено {count['remaining']} · "
                   f"Извлечение {self.capture.timings_ms.get('total_ms', 0)/1000:.2f} с · "
                   f"Время ядра {count['processing_ms']/1000:.2f} с")
        tls = "\nОбнаружены признаки TLS. Зашифрованное содержимое недоступно." if self.capture.info.tls_streams else ""
        self.view.counters.set("\n".join((read_status, analyzed, quality)) + tls)

    def selection_changed(self):
        keys = self.view.tree.selection()
        key = keys[0] if len(keys) == 1 else None
        record = self.records.get(key)
        self.view.show_detail(self.objects.get(key), record.result if record else None)
        self.sync()

    def sync(self):
        idle = self.idle
        task = self.owner.task
        controls = [
            (self.view.choose, idle), (self.view.extract, idle and self.path is not None),
            (self.view.all, idle and bool(self.admitted(False))),
            (self.view.selected, idle and bool(self.admitted(True))),
            (self.view.stop, network_task(task) and not self.stopping and not self.owner.closing),
            (self.view.details_button, len(self.view.tree.selection()) == 1),
        ]
        controls += [(button, idle and self.capture is not None) for button in self.view.export_buttons.values()]
        controls += [(radio, idle) for radio in self.view.radios]
        for button, enabled in controls:
            button.state(["!disabled" if enabled else "disabled"])

    def export(self, format):
        if not self.idle or self.capture is None:
            return
        target = filedialog.asksaveasfilename(
            parent=self.owner.root, title=f"Сохранить сетевой отчёт {format.upper()}",
            defaultextension=f".{format}", initialfile=f"stegoguard_network.{format}",
            filetypes=[(format.upper(), f"*.{format}")],
        )
        if target and self.idle:
            target = Path(target)
            try:
                include_endpoints = None
                if self.owner.data:
                    self.owner.data.protect_storage(target)
                    include_endpoints = self.owner.data.report_endpoints()
                save_report(self.capture, self.batch, self.path, target, format, include_endpoints=include_endpoints)
            except (OSError, ValueError):
                messagebox.showerror("Ошибка сохранения", "Выберите отдельный доступный файл отчёта.",
                                     parent=self.owner.root)
            else:
                self.owner.window.footer.set(f"Сетевой отчёт {format.upper()} сохранён · {target.name}")
