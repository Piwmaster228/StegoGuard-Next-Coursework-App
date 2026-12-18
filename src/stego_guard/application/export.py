"""UTF-8 reports built from a completed analysis."""

import json
from datetime import datetime, timezone
from contextlib import contextmanager
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from . import APP_VERSION, CORE_VERSION
from .contracts import CompletedAnalysis


STATUS_TEXT = {
    "suspicious": "Обнаружены признаки стеганографии",
    "not_detected": "Признаки стеганографии не обнаружены",
    "insufficient_domain_support": "Оценка без бинарного решения",
    "unsupported": "Формат или профиль не поддерживается",
    "analysis_error": "Ошибка анализа",
}
SCORE_NOTE = "fld_vote — средний знак отступов ансамбля (от −1 до +1). fld_margin — средний отступ. Скоры не являются вероятностями."
NEGATIVE_NOTE = "Отсутствие срабатывания не гарантирует отсутствия скрытой информации."
REASONS = {
    "insufficient_calibration_support": "Для JPEG в Standard нет подтверждённого общего порога.",
    "unobserved_joint_jpeg_profile": "Сочетание параметров JPEG не входит в исследованные профили.",
    "unsupported_png_mode": "Для анализа нужен нативный непрозрачный PNG L, 8 бит.",
    "unsupported_geometry": "Размеры изображения выходят за пределы профиля модели.",
    "unsupported_format": "Для анализа доступны PNG и JPEG.",
    "unsupported_animation": "Анимированный PNG не поддерживается.",
    "unsupported_jpeg_components": "Требуется 8-битный JPEG в градациях серого или YCbCr.",
    "file_size_limit": "Файл превышает лимит 32 МиБ.",
    "pixel_limit": "Изображение превышает лимит 16 000 000 пикселей.",
    "file_not_found": "Файл отсутствует.",
    "file_read_error": "Не удалось получить доступ к файлу.",
    "invalid_image_header": "Заголовок изображения повреждён или обрезан.",
    "image_decode_error": "Данные изображения повреждены или обрезаны.",
    "jpeg_decode_or_extract_error": "Не удалось декодировать JPEG или извлечь признаки.",
    "jpeg_worker_timeout": "Обработка JPEG превысила время ожидания ядра.",
    "jpeg_worker_failure": "Ошибка процесса обработки JPEG. Проверку можно повторить.",
    "incomplete_file_read": "Файл изменился или прочитан не полностью.",
}
LIMITATIONS = {
    "The source is unverified. Historical support covers Pentimento grayscale PNG with HILL/HUGO.":
        "Источник изображения не установлен. Изучены PNG в градациях серого из Pentimento с HILL/HUGO.",
    "Sensitivity was low for HILL and HUGO at 0.05 bpp on internal Evaluation.":
        "При 0,05 bpp чувствительность к HILL и HUGO на внутренней оценке была низкой.",
    "The ensemble scores are uncalibrated; the working points are preliminary.":
        "Скоры ансамбля не калиброваны. Рабочие точки предварительные.",
    "Research JPEG profile. A matching JPEG header does not establish source identity.":
        "Совпадение заголовка с исследованным JPEG-профилем не устанавливает источник файла.",
    "The simultaneous conservative JPEG working points lack calibration support.":
        "Для общего консервативного порога JPEG калибровочных данных недостаточно.",
    "The ensemble scores are uncalibrated; evaluation covered internal development cohorts.":
        "Скоры ансамбля не калиброваны. Рабочие точки оценены на выборках разработки.",
}
PATH_TEXT = re.compile(r"file:|[a-z]:[\\/]|\\|(?:^|[\s(\"'=])(?:\.\.?/|/)\S", re.I)


def reason_for(result):
    return REASONS.get(result.support_reason) or result.error_message or result.support_reason or result.error_code


def model_limits(result):
    return [LIMITATIONS.get(text, text) for text in result.limitations]


def interpretation(result):
    notes = [SCORE_NOTE]
    if result.status == "not_detected":
        notes.append(NEGATIVE_NOTE)
    if result.status == "insufficient_domain_support":
        notes.append("Для этого режима и профиля бинарное решение недоступно.")
    return notes


def _without_paths(value):
    if isinstance(value, dict):
        return {key: _without_paths(item) for key, item in value.items() if not PATH_TEXT.search(key)}
    if isinstance(value, (tuple, list)):
        return [_without_paths(item) for item in value]
    if isinstance(value, str) and PATH_TEXT.search(value):
        return None
    return value


def report_data(record: CompletedAnalysis):
    job, result = record.job, record.result
    return _without_paths({
        "schema_version": 1,
        "system": "StegoGuard-Next",
        "application_version": APP_VERSION,
        "core_version": CORE_VERSION,
        "selection": {"mode": job.mode},
        "record_count": 1,
        "summary": {"status": result.status, "binary_decision": result.decision is not None,
                    "scored": result.ranking_score is not None, "core_ms": result.elapsed_ms},
        "job_id": str(job.id),
        "completed_at": record.completed_at.isoformat(),
        "file_name": job.path.name,
        "file_size_bytes": job.stamp.size if job.stamp else None,
        "source_kind": job.source.kind,
        "analysis": result.to_dict(),
        "interpretation": interpretation(result),
    })


def display(value):
    return "Недоступно" if value is None else str(value)


def result_rows(result):
    decision = {True: "Признаки обнаружены", False: "Признаки не обнаружены", None: None}
    rows = [
        ("Режим анализа", result.analysis_mode.title()),
        ("Решение", decision[result.decision]),
        ("Классификатор", result.model_id),
        ("Скор ранжирования", result.ranking_score),
        ("Тип скора ранжирования", result.ranking_score_type),
        ("Скор решения", result.decision_score),
        ("Тип скора решения", result.decision_score_type),
    ]
    if result.threshold is not None:
        rows += [("Порог", result.threshold), ("Оператор сравнения", result.threshold_operator)]
    rows += [
        ("Время ядра, мс", None if result.elapsed_ms is None else f"{result.elapsed_ms:.2f}"),
        ("Формат", result.file_format),
        ("Ширина, px", result.image_width),
        ("Высота, px", result.image_height),
        ("Цветовой режим", result.image_mode),
        ("Версия модели", result.model_version),
        ("SHA-256 модели", result.model_sha256),
    ]
    return rows


def save_report(record: CompletedAnalysis, target: Path, format: str):
    if format not in ("json", "csv", "txt") or target.suffix.lower() != f".{format}":
        raise ValueError("Укажите расширение выбранного формата отчёта.")
    protect_sources(target, (record.job.path,))
    data = report_data(record)
    data["generated_at"] = datetime.now(timezone.utc).isoformat()
    if format == "csv":
        from .storage.reporting import report_envelope, write_summary

        payload = report_envelope("single", data["selection"], {"completed": 1, **data["summary"]}, local=False)
        payload["jobs"] = [{
            "id": data["job_id"], "kind": "single", "phase": "analysis", "name": data["file_name"],
            "mode": data["analysis"]["analysis_mode"], "completed_at": data["completed_at"], "state": "completed",
            "selected_count": 1, "application_version": APP_VERSION, "core_version": CORE_VERSION,
            "items": [{"name": data["file_name"], "size": data["file_size_bytes"], "state": "checked",
                       "analysis": data["analysis"], "format": data["analysis"]["file_format"]}],
        }]
        write_summary(target, format, payload)
        return
    if format == "json":
        content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    else:
        analysis = data["analysis"]
        rows = [
            ("Приложение", data["application_version"]), ("Ядро", data["core_version"]),
            ("Отчёт сформирован (UTC)", data["generated_at"]),
            ("Дата и время (UTC)", data["completed_at"]), ("Файл", data["file_name"]),
            ("Размер, байт", data["file_size_bytes"]),
            ("Статус", STATUS_TEXT[analysis["status"]]),
        ] + [(label, _without_paths(value)) for label, value in result_rows(record.result)]
        if analysis["support_reason"]:
            rows.append(("Причина", _without_paths(reason_for(record.result))))
            rows.append(("Код", analysis["support_reason"]))
        notes = data["interpretation"] + [LIMITATIONS.get(item, item) for item in analysis["limitations"] if item]
        content = "\n".join([data["system"], "", *(f"{label}: {display(value)}" for label, value in rows), "", *notes])
    write_report(target, content + "\n")


def protect_sources(target, sources):
    resolved = target.resolve()
    exists = target.exists()
    for source in sources:
        if resolved == source.resolve() or (exists and source.exists() and target.samefile(source)):
            raise ValueError("Выберите отдельный файл для отчёта.")


@contextmanager
def report_file(target, *, encoding="utf-8"):
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False, mode="w",
                                encoding=encoding, newline="") as file:
            temporary = Path(file.name)
            yield file
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_report(target, content, *, encoding="utf-8"):
    with report_file(target, encoding=encoding) as file:
        file.write(content)
