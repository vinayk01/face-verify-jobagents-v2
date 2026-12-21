"""Job agent API. Every route needs a password session AND a recent face check."""
import hashlib
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import llm
from ..db import get_db
from ..models import User
from ..security import verified_user
from . import profile as profiles
from . import scheduler, tailor, verifier
from .matcher import calculate_job_match
from .models import JobDocument, JobListing
from .apply_pack import build_pack
from .pdf import build_pdf

router = APIRouter(dependencies=[Depends(verified_user)])

STATUSES = ["not_applied", "saved", "applied", "interview", "offer", "rejected", "skipped"]


# ---------- helpers ----------
def _age_hours(job: JobListing):
    if not job.published_at:
        return None
    published = job.published_at
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    return round(max(0.0, (datetime.now(timezone.utc) - published).total_seconds() / 3600), 1)


def _job_out(job: JobListing, doc: JobDocument | None, full: bool = False) -> dict:
    age = _age_hours(job)
    out = {
        "id": job.id, "title": job.title, "company": job.company, "location": job.location,
        "url": job.url, "source": job.source,
        "published_at": job.published_at.isoformat() if job.published_at else None,
        "age_hours": age, "is_fresh_24h": age is not None and age <= 24,
        "remote_category": job.remote_category, "is_india_eligible": job.is_india_eligible,
        "salary_min": job.salary_min, "salary_max": job.salary_max,
        "salary_currency": job.salary_currency, "salary_period": job.salary_period,
        "match_score": job.match_score, "matched_skills": job.matched_skills or [],
        "missing_skills": job.missing_skills or [],
        "application_status": job.application_status, "notes": job.notes or "",
        "has_resume": bool(doc and doc.tailored), "has_cover_letter": bool(doc and doc.cover_letter),
    }
    if full:
        out["description"] = job.description or ""
        out["tailored"] = doc.tailored if doc else None
        out["cover_letter"] = doc.cover_letter if doc else None
        out["cover_warnings"] = (doc.cover_warnings if doc else None) or []
    else:
        out["snippet"] = (job.description or "")[:240]
    return out


def _get_job(db: Session, job_id: int) -> JobListing:
    job = db.get(JobListing, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    return job


def _doc(db: Session, job_id: int, create: bool = False) -> JobDocument | None:
    doc = db.scalar(select(JobDocument).where(JobDocument.job_id == job_id))
    if doc is None and create:
        doc = JobDocument(job_id=job_id)
        db.add(doc)
        db.flush()
    return doc


def _job_dict(job: JobListing) -> dict:
    return {"title": job.title, "company": job.company, "description": job.description or ""}


def _safe_filename(*parts: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", "_".join(p for p in parts if p)).strip("_")[:90] or "resume"


# ---------- jobs ----------
@router.get("/jobs/summary")
def summary(db: Session = Depends(get_db)):
    counts = dict(db.execute(
        select(JobListing.application_status, func.count()).group_by(JobListing.application_status)
    ).all())
    return {
        "total": sum(counts.values()),
        "by_status": {s: counts.get(s, 0) for s in STATUSES},
        "fresh_24h": db.scalar(select(func.count()).select_from(JobListing).where(JobListing.is_fresh_24h.is_(True))) or 0,
        "refreshing": scheduler.STATE["running"],
        "last_refresh": scheduler.STATE["last"],
    }


@router.post("/jobs/refresh")
def refresh():
    started = scheduler.start_refresh_in_background()
    return {"started": started, "already_running": not started}


@router.get("/jobs")
def list_jobs(
    q: str = "",
    status: str = "",
    min_score: float = Query(0, ge=0, le=100),
    india_ok: bool = False,
    fresh_only: bool = False,
    sort: str = Query("score", pattern="^(score|new)$"),
    limit: int = Query(40, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    stmt = select(JobListing)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(
            func.lower(JobListing.title).like(like),
            func.lower(JobListing.company).like(like),
            func.lower(JobListing.description).like(like),
        ))
    if status:
        if status not in STATUSES:
            raise HTTPException(400, "Unknown status.")
        stmt = stmt.where(JobListing.application_status == status)
    if min_score:
        stmt = stmt.where(JobListing.match_score >= min_score)
    if india_ok:  # hide postings that explicitly exclude India
        stmt = stmt.where(or_(JobListing.is_india_eligible.is_(None), JobListing.is_india_eligible.is_(True)))
    if fresh_only:
        stmt = stmt.where(JobListing.is_fresh_24h.is_(True))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    if sort == "new":
        stmt = stmt.order_by(JobListing.published_at.desc().nulls_last(), JobListing.id.desc())
    else:
        stmt = stmt.order_by(JobListing.match_score.desc().nulls_last(), JobListing.published_at.desc().nulls_last())
    rows = db.scalars(stmt.limit(limit).offset(offset)).all()

    docs = {}
    if rows:
        for d in db.scalars(select(JobDocument).where(JobDocument.job_id.in_([r.id for r in rows]))):
            docs[d.job_id] = d
    return {"total": total, "jobs": [_job_out(r, docs.get(r.id)) for r in rows]}


class ManualJob(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    company: str = Field(default="Unknown", min_length=1, max_length=300)
    url: str = Field(default="", max_length=1500)
    description: str = Field(min_length=50, max_length=20000)


@router.post("/jobs/manual")
def add_manual(body: ManualJob, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    url = body.url.strip()
    if url and not re.match(r"^https?://", url, re.I):
        raise HTTPException(400, "The link must start with http:// or https://")
    if not url:
        digest = hashlib.sha1(f"{body.title}|{body.company}|{body.description}".encode()).hexdigest()[:20]
        url = f"manual:{digest}"
    existing = db.scalar(select(JobListing).where(JobListing.url == url))
    if existing:
        return _job_out(existing, _doc(db, existing.id), full=True)

    job = JobListing(
        title=body.title.strip(), company=body.company.strip(), description=body.description.strip(),
        location="Added by you", url=url, source="Manual", is_remote=True, remote_category="Added by you",
        published_at=datetime.now(timezone.utc), fetched_at=datetime.now(timezone.utc),
        is_fresh_24h=True, freshness_category="Fresh - Last 24 Hours", verification_status="Added manually",
    )
    scheduler.score_into(job, profiles.get_profile(db, user.id))
    db.add(job)
    db.commit()
    return _job_out(job, None, full=True)


@router.get("/jobs/{job_id}")
def job_detail(job_id: int, db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    return _job_out(job, _doc(db, job_id), full=True)


class JobUpdate(BaseModel):
    status: str | None = None
    notes: str | None = Field(default=None, max_length=5000)


@router.patch("/jobs/{job_id}")
def update_job(job_id: int, body: JobUpdate, db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    if body.status is not None:
        if body.status not in STATUSES:
            raise HTTPException(400, "Unknown status.")
        job.application_status = body.status
    if body.notes is not None:
        job.notes = body.notes
    db.commit()
    return _job_out(job, _doc(db, job_id))


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    if job.source != "Manual":
        raise HTTPException(400, "Only jobs you added yourself can be deleted. Use the Skipped status for the rest.")
    doc = _doc(db, job_id)
    if doc:
        db.delete(doc)
    db.delete(job)
    db.commit()
    return {"ok": True}


@router.post("/jobs/{job_id}/check-link")
def check_link(job_id: int, db: Session = Depends(get_db)):
    return verifier.check_link(_get_job(db, job_id).url)


# ---------- tailoring ----------
@router.post("/jobs/{job_id}/tailor")
def tailor_job(job_id: int, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    result = tailor.tailor(profiles.get_profile(db, user.id), _job_dict(job), use_ai=True)
    doc = _doc(db, job_id, create=True)
    doc.tailored = result
    doc.tailored_at = datetime.now(timezone.utc)
    db.commit()
    return result


@router.get("/jobs/{job_id}/resume.pdf")
def job_resume_pdf(job_id: int, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    doc = _doc(db, job_id, create=True)
    if not doc.tailored:
        doc.tailored = tailor.tailor(profiles.get_profile(db, user.id), _job_dict(job), use_ai=True)
        doc.tailored_at = datetime.now(timezone.utc)
        db.commit()
    resume = doc.tailored["resume"]
    pdf = build_pdf(resume)
    filename = _safe_filename(resume["name"], "Resume", job.company) + ".pdf"
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Access-Control-Expose-Headers": "Content-Disposition",
    })


@router.get("/jobs/{job_id}/apply-pack.zip")
def apply_pack(job_id: int, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    """Resume PDF + cover letter + job + your details, for the apply agent on your computer."""
    job = _get_job(db, job_id)
    if not re.match(r"^https?://", job.url or ""):
        raise HTTPException(400, "This job has no web link, so there is nothing for the agent to open.")
    doc = _doc(db, job_id, create=True)
    profile = profiles.get_profile(db, user.id)
    if not doc.tailored:
        doc.tailored = tailor.tailor(profile, _job_dict(job), use_ai=True)
        doc.tailored_at = datetime.now(timezone.utc)
        db.commit()
    pack = build_pack(
        profile, user.email,
        {"id": job.id, "title": job.title, "company": job.company, "url": job.url, "source": job.source},
        build_pdf(doc.tailored["resume"]), doc.cover_letter,
    )
    filename = _safe_filename("apply", job.company, job.title) + ".zip"
    return Response(pack, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Access-Control-Expose-Headers": "Content-Disposition",
    })


@router.post("/jobs/{job_id}/cover-letter")
def job_cover_letter(job_id: int, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    profile = profiles.get_profile(db, user.id)
    doc = _doc(db, job_id, create=True)
    tailored = doc.tailored or tailor.tailor(profile, _job_dict(job), use_ai=False)
    try:
        letter = tailor.cover_letter(profile, _job_dict(job), tailored)
    except llm.LLMError as exc:
        db.rollback()
        raise HTTPException(502, f"The language model is not reachable ({exc}). Check OLLAMA_URL and that the model is pulled.")
    doc.cover_letter = letter["text"]
    doc.cover_warnings = letter["warnings"]
    doc.cover_at = datetime.now(timezone.utc)
    db.commit()
    return {"text": letter["text"], "warnings": letter["warnings"]}


# ---------- base resume ----------
@router.get("/profile")
def read_profile(user: User = Depends(verified_user), db: Session = Depends(get_db)):
    return profiles.get_profile(db, user.id)


@router.put("/profile")
def write_profile(body: dict, user: User = Depends(verified_user), db: Session = Depends(get_db)):
    try:
        saved = profiles.save_profile(db, user.id, body)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise HTTPException(422, f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']}")
    first_user = db.scalar(select(User.id).order_by(User.id).limit(1))
    rescored = scheduler.rescore_all(db, saved) if first_user == user.id else 0
    return {"profile": saved, "rescored": rescored}


@router.post("/profile/reset")
def reset_profile(user: User = Depends(verified_user), db: Session = Depends(get_db)):
    p = profiles.reset_profile(db, user.id)
    first_user = db.scalar(select(User.id).order_by(User.id).limit(1))
    if first_user == user.id:
        scheduler.rescore_all(db, p)
    return p


@router.get("/profile/resume.pdf")
def base_resume_pdf(user: User = Depends(verified_user), db: Session = Depends(get_db)):
    profile = profiles.get_profile(db, user.id)
    pdf = build_pdf(tailor.tailor(profile, None, use_ai=False)["resume"])
    filename = _safe_filename(profile["name"], "Resume") + ".pdf"
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Access-Control-Expose-Headers": "Content-Disposition",
    })
