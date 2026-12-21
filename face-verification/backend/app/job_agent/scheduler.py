"""Fetches jobs from the public boards, scores them against the owner's resume and stores them."""
import asyncio
import logging
import re
import threading
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from bs4 import BeautifulSoup
from sqlalchemy import delete, exists, select

from ..config import settings
from ..db import SessionLocal
from .matcher import calculate_job_match
from .models import JobDocument, JobListing
from .profile import owner_profile
from .search import search_jobs

log = logging.getLogger("job_agent")

STATE = {"running": False, "last": None}
_lock = threading.Lock()

_COLUMNS = {
    "title": 300, "company": 300, "location": 500, "url": 1500, "source": 100,
    "remote_category": 100, "freshness_category": 100, "verification_status": 50,
    "salary_currency": 10, "salary_period": 30,
}


def clean_description(html: str) -> str:
    text = BeautifulSoup(html or "", "html.parser").get_text("\n")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:20000]


def _dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _fields(job: dict) -> dict:
    out = dict(job)
    out["description"] = clean_description(job.get("description"))
    out["published_at"] = _dt(job.get("published_at"))
    out["fetched_at"] = datetime.now(timezone.utc)
    for key, limit in _COLUMNS.items():
        if isinstance(out.get(key), str):
            out[key] = out[key][:limit]
    for key in ("salary_min", "salary_max"):
        try:
            out[key] = float(out[key]) if out.get(key) is not None else None
        except (TypeError, ValueError):
            out[key] = None
    return out


def score_into(row: JobListing, profile: dict) -> None:
    m = calculate_job_match({
        "title": row.title, "description": row.description,
        "published_at": row.published_at, "is_india_eligible": row.is_india_eligible,
    }, profile)
    row.match_score = m["match_score"]
    row.matched_skills = m["matched_skills"]
    row.missing_skills = m["missing_skills"]


def rescore_all(db, profile: dict) -> int:
    rows = db.scalars(select(JobListing)).all()
    for row in rows:
        score_into(row, profile)
    db.commit()
    return len(rows)


def _store(db, found: list[dict], profile: dict) -> int:
    existing = {u: i for i, u in db.execute(select(JobListing.id, JobListing.url)).all()}
    new = 0
    for job in found:
        data = _fields(job)
        url = data.get("url")
        if not url or len(url) > 1500 or not data.get("title"):
            continue
        row = db.get(JobListing, existing[url]) if url in existing else None
        allowed = {c.name for c in JobListing.__table__.columns} - {
            "id", "application_status", "notes", "created_at", "updated_at",
        }
        values = {k: v for k, v in data.items() if k in allowed}
        if row is None:
            row = JobListing(**values)
            db.add(row)
            new += 1
        else:
            for k, v in values.items():
                setattr(row, k, v)
        score_into(row, profile)
    db.commit()
    return new


def _cleanup(db) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.job_retention_days)
    stale = select(JobListing.id).where(
        JobListing.application_status == "not_applied",
        JobListing.source != "Manual",
        JobListing.updated_at < cutoff,
        ~exists().where(JobDocument.job_id == JobListing.id),
    )
    ids = [i for (i,) in db.execute(stale).all()]
    if ids:
        db.execute(delete(JobListing).where(JobListing.id.in_(ids)))
        db.commit()
    return len(ids)


def refresh_jobs() -> dict:
    """Run one refresh. Safe to call from any thread; a second call while one runs is skipped."""
    if not _lock.acquire(blocking=False):
        return {"skipped": True}
    STATE["running"] = True
    started = datetime.now(timezone.utc)
    summary = {"at": started.isoformat(), "error": None}
    db = SessionLocal()
    try:
        result = asyncio.run(search_jobs())
        profile = owner_profile(db)
        summary["new"] = _store(db, result["jobs"], profile)
        summary["removed"] = _cleanup(db)
        summary["fetched"] = result["total_jobs"]
        summary["source_counts"] = result["source_counts"]
        summary["source_errors"] = result["source_errors"]
    except Exception as exc:  # keep the scheduler alive whatever happens
        db.rollback()
        log.exception("job refresh failed")
        summary["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        db.close()
        summary["seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
        STATE["last"] = summary
        STATE["running"] = False
        _lock.release()
    return summary


def start_refresh_in_background() -> bool:
    if STATE["running"]:
        return False
    threading.Thread(target=refresh_jobs, name="job-refresh", daemon=True).start()
    return True


def start_scheduler() -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(
        refresh_jobs, "interval", hours=max(1, settings.job_refresh_hours),
        id="refresh", max_instances=1, coalesce=True,
    )
    if settings.job_refresh_on_start:
        sched.add_job(
            refresh_jobs, "date", id="initial",
            run_date=datetime.now(timezone.utc) + timedelta(seconds=20),
        )
    sched.start()
    return sched
