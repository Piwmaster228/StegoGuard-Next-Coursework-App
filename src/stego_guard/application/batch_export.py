"""Export finalized and partial batches using the shared report writer."""

import csv
from datetime import datetime, timezone
from io import StringIO
import json

from . import APP_VERSION, CORE_VERSION
from .batch import BatchResult, BatchState
from .export import (NEGATIVE_NOTE, SCORE_NOTE, _without_paths, protect_sources, reason_for, write_report)


BATCH_NOTES = (
    SCORE_NOTE, NEGATIVE_NOTE,
    "Доля срабатываний описывает решения ансамблей. Для оценки качества нужна истинная разметка.",
    "Покрытие рассчитано от всех файлов задания, включая непроверенные.",
)


def report_data(batch: BatchResult):
    batch_id = str(batch.job.id)
    items = []
    for index, item in enumerate(batch.job.items):
        result = batch.records[index].result if index < len(batch.records) else None
        relative = item.relative_path
        if relative is not None and (relative.anchor or ".." in relative.parts or relative.name != item.path.name):
            relative = None
        items.append({
            "file_name": item.path.name,
            "relative_path": relative.as_posix() if relative else None,
            "file_size_bytes": item.stamp.size if item.stamp else None,
            "state": "checked" if result is not None else "unchecked",
            "analysis": _without_paths(result.to_dict()) if result is not None else None,
        })
    return {
        "schema_version": 1, "system": "StegoGuard-Next", "application_version": APP_VERSION,
        "core_version": CORE_VERSION, "batch_id": batch_id, "source_kind": batch.job.source.kind,
        "mode": batch.job.mode, "state": batch.state, "started_at": batch.started_at.isoformat(),
        "completed_at": batch.completed_at.isoformat(), "elapsed_ms": batch.elapsed_ms,
        "totals": batch.totals, "items": items, "interpretation": BATCH_NOTES, "error": _without_paths(batch.error),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selection": {"batch_id": batch_id, "mode": batch.job.mode},
        "record_count": len(batch.records),
    }


def csv_value(value):
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(
            ("=", "+", "-", "@", "＝", "＋", "－", "＠"))):
        return "'" + value
    return value


def csv_report(batch, data):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(("file_name", "relative_path", "state", "format", "status", "mode", "model",
                     "ranking_score_type", "ranking_score", "decision_score_type", "decision_score",
                     "threshold", "threshold_operator", "elapsed_ms", "reason", "fld_vote", "fld_margin",
                     "application_version", "core_version", "generated_at", "selection", "record_count",
                     "totals", "interpretation"))
    for index, row in enumerate(data["items"]):
        result = row["analysis"] or {}
        reason = _without_paths(reason_for(batch.records[index].result)) if result else None
        values = (row["file_name"], row["relative_path"], row["state"], result.get("file_format"),
                  result.get("status"), data["mode"], result.get("model_id"), result.get("ranking_score_type"),
                  result.get("ranking_score"), result.get("decision_score_type"), result.get("decision_score"),
                  result.get("threshold"), result.get("threshold_operator"), result.get("elapsed_ms"), reason,
                  result.get("fld_vote"), result.get("fld_margin"), data["application_version"],
                  data["core_version"], data["generated_at"], json.dumps(data["selection"]),
                  data["record_count"], json.dumps(data["totals"]), " ".join(data["interpretation"]))
        writer.writerow(csv_value(value) for value in values)
    return stream.getvalue()


def text_report(data):
    totals = data["totals"]
    states = {"completed": "Завершено", "stopped": "Остановлено", "failed": "Техническая ошибка"}
    lines = [
        f"StegoGuard-Next {data['application_version']} · {data['core_version']}",
        f"Отчёт сформирован (UTC) · {data['generated_at']}",
        f"Пакет {data['batch_id']} · {data['mode'].title()} · {states[data['state']]}",
        f"Начало (UTC): {data['started_at']}", f"Окончание (UTC): {data['completed_at']}",
        f"Добавлено: {totals['total']}. Завершено: {totals['completed']}. Непроверено: {totals['remaining']}.",
    ]
    for key, title in (
        ("suspicious", "Обнаружены признаки"), ("not_detected", "Признаки не обнаружены"),
        ("insufficient_domain_support", "Оценка без решения"), ("unsupported", "Не поддерживаются"),
        ("analysis_error", "Ошибки анализа"),
    ):
        lines.append(f"{title}: {totals['statuses'][key]}")
    lines.extend((
        f"Покрытие решением: {totals['binary_coverage']:.2%}. Покрытие скором: {totals['score_coverage']:.2%}.",
        f"Время пакета: {data['elapsed_ms']:.2f} мс. Суммарное время ядра: {totals['processing_ms']:.2f} мс.",
    ))
    if data["error"]:
        lines.append(data["error"])
    suspicious = [
        row["relative_path"] or row["file_name"] for row in data["items"]
        if row["analysis"] and row["analysis"]["status"] == "suspicious"
    ]
    return "\n".join([*lines, "", "Файлы с обнаруженными признаками", *(suspicious or ["Нет срабатываний"]),
                      "", *data["interpretation"]]) + "\n"


def save_batch_report(batch, target, format):
    if batch.state not in (BatchState.COMPLETED, BatchState.STOPPED, BatchState.FAILED):
        raise ValueError("Дождитесь окончания обработки.")
    if format not in ("json", "csv", "txt") or target.suffix.lower() != f".{format}":
        raise ValueError("Укажите расширение выбранного формата отчёта.")
    protect_sources(target, (item.path for item in batch.job.items))
    data = report_data(batch)
    if format == "json":
        write_report(target, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    elif format == "csv":
        write_report(target, csv_report(batch, data), encoding="utf-8-sig")
    else:
        write_report(target, text_report(data))
