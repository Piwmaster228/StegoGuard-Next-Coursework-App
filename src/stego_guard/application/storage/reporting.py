"""Shared report envelope and formats for selected history and statistics."""

import csv
from dataclasses import asdict
from datetime import datetime
import json

from .. import APP_VERSION, CORE_VERSION
from ..batch_export import csv_value
from ..export import NEGATIVE_NOTE, SCORE_NOTE, protect_sources, report_file
from .repository import Filters, ORDER, utc_now
from .statistics import statistics


NOTES = (
    "Число подозрительных результатов отражает срабатывания Detector. "
    "Для оценки качества классификатора нужна истинная разметка.",
    SCORE_NOTE, NEGATIVE_NOTE,
    "Знаменатель покрытия — выбранные элементы отчёта, включая непроверенные. "
    "Среднее время рассчитано по результатам с зарегистрированным временем ядра.",
)


def date_display(value, local):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return (parsed.astimezone() if local else parsed).isoformat(timespec="seconds")


def report_envelope(scope, filters, summary, *, local, endpoints=False):
    return {
        "schema_version": 1, "system": "StegoGuard-Next",
        "application_version": APP_VERSION, "core_version": CORE_VERSION,
        "generated_at": date_display(utc_now(), local),
        "time_display": "local" if local else "utc",
        "filter_period_basis": "job_created_at_local_calendar",
        "scope": scope, "selection": filters, "include_sensitive_network_metadata": endpoints,
        "record_count": summary["completed"], "summary": summary, "interpretation": NOTES,
    }


def history_report(repository, filters=Filters(), ids=(), *, summary_only=False, local=True, endpoints=False):
    with repository.connection() as db:
        data, jobs = report_snapshot(repository, db, filters, ids, summary_only, local, endpoints)
        if not summary_only:
            data["jobs"] = list(jobs)
        return data


def report_snapshot(repository, db, filters, ids, summary_only, local, endpoints):
    summary = statistics(db, filters, ids, local=local)
    data = report_envelope("statistics" if summary_only else "history",
                           asdict(filters) | {"job_ids": ids}, summary, local=local,
                           endpoints=endpoints and not summary_only)
    # The caller consumes this iterator inside the same SQLite snapshot as the statistics.
    jobs = None if summary_only else iter_jobs(repository, db, filters, ids, local, endpoints)
    return data, jobs


def iter_jobs(repository, db, filters, ids, local, endpoints):
    where, values = filters.jobs(ids)
    for row in db.execute(f"SELECT j.* FROM analysis_jobs j WHERE {where} ORDER BY {ORDER[filters.sort]}", values):
        job = dict(row)
        for key in ("created_at", "started_at", "completed_at"):
            job[key] = date_display(job[key], local)
        capture = job.pop("capture_json")
        job["capture"] = json.loads(capture) if capture else None
        job["items"] = [read_item(item, local, endpoints) for item in repository.read_items(db, job["id"], filters)]
        yield job


def read_item(item, local, endpoints):
    context = item.pop("network_json")
    result = item.pop("result_json")
    item["network"] = json.loads(context) if context else None
    if item["network"]:
        if not endpoints:
            item["network"].pop("endpoints", None)
        elif (fields := item["network"].get("endpoints")):
            fields["frame_time"] = date_display(fields["frame_time"], local)
    item["analysis"] = json.loads(result) if result else None
    item["completed_at"] = date_display(item["completed_at"], local)
    return item


REPORT_FIELDS = ("application_version", "core_version", "generated_at", "time_display", "scope",
                 "selection", "record_count", "summary", "interpretation", "include_sensitive_network_metadata")
JOB_FIELDS = ("id", "kind", "phase", "name", "mode", "created_at", "started_at", "completed_at",
              "state", "selected_count", "elapsed_ms", "reason", "application_version", "core_version", "capture")
ITEM_FIELDS = ("ordinal", "name", "format", "size", "width", "height", "image_mode", "state",
               "completed_at", "network")
ANALYSIS_FIELDS = ("status", "model_id", "model_version", "fld_vote", "fld_margin",
                   "ranking_score_type", "ranking_score", "decision_score_type", "decision_score",
                   "decision", "threshold", "threshold_operator", "elapsed_ms", "support_reason", "error_code")


def cell(value):
    if isinstance(value, (tuple, list, dict)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return value


def write_csv(file, data, jobs):
    writer = csv.writer(file, delimiter=";")
    writer.writerow(("row_type", *REPORT_FIELDS, *("job_" + key for key in JOB_FIELDS),
                     *("item_" + key for key in ITEM_FIELDS), *ANALYSIS_FIELDS))
    writer.writerow(("report", *(csv_value(cell(data[key])) for key in REPORT_FIELDS)))
    empty = [None] * len(REPORT_FIELDS)
    for job in jobs:
        fields = [cell(job.get(key)) for key in JOB_FIELDS]
        writer.writerow(csv_value(value) for value in ("job", *empty, *fields))
        for item in job["items"]:
            analysis = item["analysis"] or {}
            writer.writerow(csv_value(value) for value in (
                "item", *empty, *fields,
                *(cell(item.get(key)) for key in ITEM_FIELDS),
                *(analysis.get(key) for key in ANALYSIS_FIELDS),
            ))


def text_lines(data, jobs):
    yield f"StegoGuard-Next {APP_VERSION} · {CORE_VERSION}"
    for field in REPORT_FIELDS:
        yield f"{field} = {cell(data[field])}"
    for job in jobs:
        yield ""
        yield f"{job['name']} · {job['state']} · {job['id']}"
        yield from (f"  {field} = {cell(job.get(field))}" for field in JOB_FIELDS)
        for item in job["items"]:
            yield f"  {item['name']} · {item['state']}"
            yield from (f"    {field} = {cell(item.get(field))}" for field in ITEM_FIELDS)
            yield "    analysis = " + json.dumps(item["analysis"], ensure_ascii=False, allow_nan=False)


def write_json(file, data, jobs):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if jobs is None:
        file.write(text + "\n")
        return
    file.write(text.rstrip()[:-1].rstrip() + ',\n  "jobs": [')
    separator = "\n"
    for job in jobs:
        file.write(separator)
        file.write(json.dumps(job, ensure_ascii=False, allow_nan=False))
        separator = ",\n"
    file.write("\n  ]\n}\n")


def write_summary(target, format, data, jobs=None):
    if format not in ("json", "csv", "txt") or target.suffix.lower() != "." + format:
        raise ValueError("Invalid report format")
    if "jobs" in data:
        data = dict(data)
        jobs = data.pop("jobs")
    with report_file(target, encoding="utf-8-sig" if format == "csv" else "utf-8") as file:
        if format == "json":
            write_json(file, data, jobs)
        elif format == "csv":
            write_csv(file, data, jobs or ())
        else:
            file.writelines(line + "\n" for line in text_lines(data, jobs or ()))


def save_history(repository, target, format, *, filters=Filters(), ids=(), summary_only=False,
                 local=True, endpoints=False):
    database = repository.path
    protect_sources(target, (database, database.with_suffix(".lock"), database.with_name("settings.json"),
                             *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))))
    with repository.connection() as db:
        data, jobs = report_snapshot(repository, db, filters, ids, summary_only, local, endpoints)
        write_summary(target, format, data, jobs)
