"""Counts and charts derived from stored detector results."""

from datetime import date, datetime, time, timedelta, timezone

from stego_guard.detector import Status

from .repository import Filters, ITEMS


def period_bounds(period, start="", end="", *, today=None):
    today = today or date.today()
    if period == "all":
        return None, None
    if period == "custom":
        lower = date.fromisoformat(start)
        upper = date.fromisoformat(end)
        if lower > upper:
            raise ValueError("Invalid date range")
    else:
        lower = today - timedelta(days={"today": 0, "week": 6, "month": 29}[period])
        upper = today
    return tuple(datetime.combine(value, time()).astimezone(timezone.utc).isoformat()
                 for value in (lower, upper + timedelta(days=1)))


def statistics(db, filters=Filters(), ids=(), *, local=True):
    jobs, job_values = filters.jobs(ids)
    items, item_values = filters.items()
    job_counts = dict(db.execute(f"""
        SELECT state, count(*) FROM analysis_jobs j WHERE {jobs} GROUP BY state
        """, job_values).fetchall())
    scope = f"FROM analysis_jobs j JOIN ({ITEMS}) ON i.job_id=j.id WHERE {jobs} AND {items}"
    values = job_values + item_values
    row = db.execute(f"""
        SELECT count(r.status) AS completed,
               count(CASE WHEN i.state='unchecked' THEN 1 END) AS unchecked,
               count(CASE WHEN i.state='not_selected' THEN 1 END) AS not_selected,
               count(CASE WHEN i.state='extraction_error' THEN 1 END) AS extraction_errors,
               count(r.decision) AS binary_decisions, count(r.ranking_score) AS scored,
               count(r.elapsed_ms) AS timed, avg(r.elapsed_ms) AS average_core_ms,
               sum(r.elapsed_ms) AS total_core_ms
        {scope}
        """, values).fetchone()
    selected = row["completed"] + row["unchecked"]
    # Chart timestamps refer to the check completion. Period selection uses job creation.
    date_sql = "date(r.completed_at, 'localtime')" if local else "date(r.completed_at)"
    groups = {
        "statuses": "r.status",
        "dates": date_sql,
        "formats": "CASE WHEN i.format IN ('PNG','JPEG') THEN i.format ELSE 'other' END",
        "sources": "j.kind",
        "modes": "j.mode",
        "models": "coalesce(r.model, 'none')",
    }
    distributions = {
        name: dict(db.execute(f"""
            SELECT {group}, count(*) {scope} AND r.status IS NOT NULL GROUP BY 1 ORDER BY 1
            """, values).fetchall())
        for name, group in groups.items()
    }
    distributions["statuses"] = {
        status.value: distributions["statuses"].get(status.value, 0) for status in Status
    }
    return {
        "jobs": sum(job_counts.values()), "job_states": job_counts,
        "stopped": job_counts.get("stopped", 0), "failed_jobs": job_counts.get("failed", 0),
        **dict(row), "selected": selected,
        "binary_coverage": row["binary_decisions"] / selected if selected else None,
        "score_coverage": row["scored"] / selected if selected else None,
        "distributions": distributions,
    }


def load_statistics(repository, filters=Filters(), *, local=True):
    with repository.connection() as db:
        return statistics(db, filters, local=local)
