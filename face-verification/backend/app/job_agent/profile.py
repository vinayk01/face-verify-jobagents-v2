"""Resume profile: schema, defaults, storage."""
import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import User
from .models import ResumeProfile

DEFAULT_PATH = Path(__file__).with_name("default_profile.json")


class Skill(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    items: list[str] = Field(max_length=80)


class Role(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    company: str = Field(min_length=1, max_length=120)
    dates: str = Field(default="", max_length=60)
    bullets: list[str] = Field(default_factory=list, max_length=20)


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    bullets: list[str] = Field(default_factory=list, max_length=10)


class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    contact: str = Field(default="", max_length=300)
    headline: str = Field(default="", max_length=160)
    summary: str = Field(min_length=20, max_length=1500)
    experience_years: float = Field(default=0, ge=0, le=60)
    target_roles: list[str] = Field(default_factory=list, max_length=30)
    skills: list[Skill] = Field(default_factory=list, max_length=20)
    experience: list[Role] = Field(default_factory=list, max_length=12)
    projects: list[Project] = Field(default_factory=list, max_length=10)
    education: str = Field(default="", max_length=400)


def clean(data: dict) -> dict:
    """Validate + normalise. Raises pydantic.ValidationError."""
    p = Profile.model_validate(data).model_dump()
    p["target_roles"] = [r.strip().lower() for r in p["target_roles"] if r.strip()]
    for s in p["skills"]:
        s["items"] = [i.strip() for i in s["items"] if i.strip()]
    for r in p["experience"]:
        r["bullets"] = [b.strip() for b in r["bullets"] if b.strip()]
    for pr in p["projects"]:
        pr["bullets"] = [b.strip() for b in pr["bullets"] if b.strip()]
    return p


def default_profile() -> dict:
    return clean(json.loads(DEFAULT_PATH.read_text(encoding="utf-8")))


def get_profile(db: Session, user_id: int) -> dict:
    row = db.get(ResumeProfile, user_id)
    if row:
        try:
            return clean(row.data)
        except Exception:
            pass
    return default_profile()


def save_profile(db: Session, user_id: int, data: dict) -> dict:
    p = clean(data)
    row = db.get(ResumeProfile, user_id)
    if row:
        row.data = p
        row.updated_at = datetime.now(timezone.utc)
    else:
        db.add(ResumeProfile(user_id=user_id, data=p))
    db.commit()
    return p


def reset_profile(db: Session, user_id: int) -> dict:
    row = db.get(ResumeProfile, user_id)
    if row:
        db.delete(row)
        db.commit()
    return default_profile()


def owner_profile(db: Session) -> dict:
    """The profile used to score the shared job list: the first account's."""
    owner_id = db.scalar(select(User.id).order_by(User.id).limit(1))
    return get_profile(db, owner_id) if owner_id else default_profile()


def flat_skills(profile: dict) -> list[str]:
    seen, out = set(), []
    for group in profile["skills"]:
        for item in group["items"]:
            if item.lower() not in seen:
                seen.add(item.lower())
                out.append(item)
    return out
