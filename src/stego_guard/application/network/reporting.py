"""Network reports with explicit extraction and application analysis states."""

import csv
from dataclasses import asdict, fields
from datetime import datetime, timezone
from io import StringIO
import json

from .. import APP_VERSION, CORE_VERSION
from ..batch_export import BATCH_NOTES, csv_value, report_data as batch_report_data
from ..export import STATUS_TEXT, protect_sources, write_report
from .contracts import ObjectState, PROTOCOLS


NO_IMAGES = "Изображения, доступные для анализа в поддерживаемых протоколах, не обнаружены"
PRIVACY = "В отчёте могут быть чувствительные сетевые метаданные, включая IP-адреса."
FRAME_TIME = "Время последнего захваченного кадра из использованных байтов HTTP-ответа (UTC)"
OBJECT_LABELS = {
    ObjectState.COMPLETE: "Извлечён полностью",
    ObjectState.INCOMPLETE: "Неполная передача",
    ObjectState.UNCONFIRMED: "Полнота не подтверждена",
    ObjectState.REJECTED: "Отклонён",
    ObjectState.NON_IMAGE: "Другой тип содержимого",
}
REASONS = {
    "unsupported_image_format": "Содержимое не распознано как PNG или JPEG.",
    "image_size_limit": "Изображение превышает предел размера файла.",
    "workspace_limit": "Достигнут предел количества или суммарного размера изображений.",
    "image_decode_or_pixels": "Данные изображения повреждены или превышен лимит пикселей.",
    "response_status_or_encoding": "HTTP-статус, частичный диапазон или кодирование вне поддержанного профиля.",
    "tcp_gap_or_truncated_body": "Доступно меньше байтов, чем заявлено в Content-Length.",
    "request_or_origin_missing": "Начало TCP-соединения или соответствующий GET не подтверждены.",
    "transfer_encoding": "Transfer-Encoding не поддерживается.",
    "content_length": "Нет однозначного Content-Length.",
    "protocol_upgrade": "Ответ переключает протокол или выходит за пределы HTTP-профиля.",
    "http_header": "Неполный или неподдерживаемый заголовок HTTP.",
    "conflicting_retransmission": "Перекрывающиеся повторные сегменты содержат разные байты.",
}
NOTES = (
    *BATCH_NOTES,
    "Покрытие стегоанализом относится к выбранному списку допущенных изображений.",
    "HTTP-объекты учитываются в пределах распознанного профиля. Зашифрованное содержимое недоступно.",
    "IP-адрес соответствует кадрам захвата и сам по себе не устанавливает личность.",
    PRIVACY,
)


def report_data(capture, batch=None):
    report = batch_report_data(batch) if batch is not None else None
    by_path = {}
    if report is not None:
        by_path = {item.path: row for item, row in zip(batch.job.items, report["items"])}
    objects = []
    for item in capture.objects:
        row = {field.name: getattr(item, field.name) for field in fields(item) if field.name not in ("path", "stamp")}
        row["sender"] = asdict(item.sender) if item.sender else None
        row["receiver"] = asdict(item.receiver) if item.receiver else None
        row["frame_time"] = item.frame_time.isoformat() if item.frame_time else None
        row["metadata_omissions"] = {
            key: "Поле отсутствует в однозначно привязанных кадрах или HTTP-заголовке."
            for key in ("stream", "sender", "receiver", "first_frame", "last_frame", "frame_time", "mime")
            if row[key] is None
        }
        selected = by_path.get(item.path)
        row["analysis_state"] = selected["state"] if selected else ("not_selected" if item.path else "ineligible")
        row["analysis"] = selected["analysis"] if selected else None
        objects.append(row)
    info = asdict(capture.info)
    for key in ("first_time", "last_time"):
        info[key] = info[key].isoformat() if info[key] else None
    counts = {
        "http_objects": len(objects), "image_candidates": sum(row["candidate"] for row in objects),
        "admitted": sum(row["state"] == ObjectState.COMPLETE for row in objects),
        "incomplete": sum(row["state"] == ObjectState.INCOMPLETE for row in objects),
        "unconfirmed": sum(row["state"] == ObjectState.UNCONFIRMED for row in objects),
        "rejected": sum(row["state"] == ObjectState.REJECTED for row in objects),
        "not_selected": sum(row["analysis_state"] == "not_selected" for row in objects),
    }
    return {
        "schema_version": 1, "system": "StegoGuard-Next", "application_version": APP_VERSION, "core_version": CORE_VERSION,
        "capture": info, "tshark_version": capture.version, "limits": asdict(capture.limits),
        "protocols": PROTOCOLS, "frame_time_semantics": FRAME_TIME,
        "extraction_counts": counts, "extraction_timings_ms": capture.timings_ms,
        "extraction_error": capture.error, "extraction_error_code": capture.error_code,
        "batch": {key: value for key, value in report.items() if key != "items"} if report else None,
        "objects": objects, "interpretation": NOTES,
        "generated_at": datetime.now(timezone.utc).isoformat(), "record_count": len(batch.records) if batch else 0,
        "selection": {"capture_sha256": capture.info.sha256, "mode": batch.job.mode if batch else None},
        "summary": {"extraction": counts, "analysis": report["totals"] if report else None},
    }


def csv_content(data):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    keys = ("id", "name", "state", "protocol", "stream", "first_frame", "last_frame", "frame_time",
            "mime", "size", "format", "width", "height", "sha256", "reason", "analysis_state")
    analysis_keys = ("analysis_mode", "status", "model_id", "ranking_score_type", "ranking_score",
                     "decision_score_type", "decision_score", "threshold", "threshold_operator", "elapsed_ms",
                     "support_reason", "fld_vote", "fld_margin")
    writer.writerow(("capture_name", "capture_format", "capture_sha256", "capture_size", "tshark_version", "packets",
                     "extraction_error_code",
                     *keys, "sender_ip", "sender_port", "receiver_ip", "receiver_port", *analysis_keys,
                     "application_version", "core_version", "generated_at", "selection", "record_count",
                     "totals", "interpretation"))
    capture = data["capture"]
    for row in data["objects"] or [{}]:
        analysis = row.get("analysis") or {}
        sender, receiver = row.get("sender") or {}, row.get("receiver") or {}
        values = (capture["name"], capture["format"], capture["sha256"], capture["size"], data["tshark_version"],
                  capture["packets"], data["extraction_error_code"],
                  *(row.get(key) for key in keys), sender.get("ip"), sender.get("port"), receiver.get("ip"),
                  receiver.get("port"), *(analysis.get(key) for key in analysis_keys),
                  data["application_version"], data["core_version"], data["generated_at"],
                  json.dumps(data["selection"]), data["record_count"],
                  json.dumps(data["summary"]), " ".join(data["interpretation"]))
        writer.writerow(csv_value(value) for value in values)
    return stream.getvalue()


def text_content(data):
    info = data["capture"]
    lines = [f"StegoGuard-Next {APP_VERSION} · {CORE_VERSION}",
             f"Отчёт сформирован (UTC) · {data['generated_at']}",
             f"Дамп: {info['name']} · {info['format'] or 'неизвестный формат'}",
             f"SHA-256: {info['sha256'] or 'недоступно'} · TShark: {data['tshark_version'] or 'недоступно'}",
             f"Кадров: {info['packets'] if info['packets'] is not None else 'недоступно'}",
             f"HTTP-объектов: {data['extraction_counts']['http_objects']}. "
             f"Допущено изображений: {data['extraction_counts']['admitted']}.",
             f"Совместимый профиль: {', '.join(data['protocols'])}.", FRAME_TIME, ""]
    if data["extraction_error"]:
        lines.append(data["extraction_error"])
    if data["batch"]:
        batch = data["batch"]
        totals = batch["totals"]
        lines.append(f"Режим: {batch['mode']}. Пакет: {batch['state']}. "
                     f"Проверено: {totals['completed']} из {totals['total']}.")
    if not data["extraction_counts"]["admitted"]:
        lines.append(NO_IMAGES)
    for row in data["objects"]:
        if not row["candidate"] and row["state"] == ObjectState.NON_IMAGE:
            continue
        source = row["sender"] or {}
        destination = row["receiver"] or {}
        analysis = row["analysis"]
        status = STATUS_TEXT[analysis["status"]] if analysis else row["analysis_state"]
        lines.append(f"{row['id']} · {row['name']} · {OBJECT_LABELS[row['state']]} · {status}")
        lines.append(f"  TCP {row['stream']} · {source.get('ip', '?')}:{source.get('port', '?')} → "
                     f"{destination.get('ip', '?')}:{destination.get('port', '?')} · "
                     f"кадры {row['first_frame']}–{row['last_frame']} · {row['frame_time']}")
        lines.append(f"  MIME {row['mime']} · Размер {row['size']} байт · SHA-256 {row['sha256']}")
        if analysis and analysis["ranking_score"] is not None:
            lines.append(f"  {analysis['model_id']} · {analysis['ranking_score_type']} = {analysis['ranking_score']}")
        if analysis and analysis["threshold"] is not None:
            lines.append(f"  Решение: {analysis['decision_score_type']} {analysis['decision_score']} "
                         f"{analysis['threshold_operator']} {analysis['threshold']}")
        if row["reason"] or (analysis and analysis["support_reason"]):
            lines.append(f"  Причина: {row['reason'] or analysis['support_reason']}")
    return "\n".join([*lines, "", *data["interpretation"]]) + "\n"


def save_report(capture, batch, source, target, format, *, include_endpoints=None):
    if format not in ("json", "csv", "txt") or target.suffix.lower() != f".{format}":
        raise ValueError("Укажите расширение выбранного формата отчёта.")
    protect_sources(target, (source, *(item.path for item in capture.objects if item.path)))
    data = report_data(capture, batch)
    for row in data["objects"]:
        if include_endpoints is not None:
            row["name"] = row["id"]
        if include_endpoints is False:
            for key in ("stream", "first_frame", "last_frame", "frame_time", "sender", "receiver", "mime"):
                row[key] = None
                row["metadata_omissions"][key] = "Поле исключено настройками конфиденциальности отчёта."
    if include_endpoints is False:
        data["capture"]["first_time"] = data["capture"]["last_time"] = None
    if format == "json":
        write_report(target, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    elif format == "csv":
        write_report(target, csv_content(data), encoding="utf-8-sig")
    else:
        write_report(target, text_content(data))
