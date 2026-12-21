from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    ForeignKey,
    DateTime,
    Float,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


def now():
    return datetime.now(timezone.utc)


class JobListing(Base):
    __tablename__ = "job_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    company: Mapped[str] = mapped_column(String(300), nullable=False)

    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(500), nullable=True)

    url: Mapped[str] = mapped_column(String(1500), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)

    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, nullable=False
    )

    age_hours: Mapped[float | None] = mapped_column(Float, nullable=True)

    is_remote: Mapped[bool] = mapped_column(Boolean, default=False)
    is_india_eligible: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True
    )

    remote_category: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )

    freshness_category: Mapped[str | None] = mapped_column(
        String(100), nullable=True
    )

    is_fresh_24h: Mapped[bool] = mapped_column(Boolean, default=False)

    location_restrictions: Mapped[list | None] = mapped_column(
        JSON, nullable=True
    )

    timezone_restrictions: Mapped[list | None] = mapped_column(
        JSON, nullable=True
    )

    salary_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    salary_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(
        String(10), nullable=True
    )
    salary_period: Mapped[str | None] = mapped_column(
        String(30), nullable=True
    )

    verification_status: Mapped[str] = mapped_column(
        String(50), default="pending", nullable=False
    )

    matched_skills: Mapped[list | None] = mapped_column(
        JSON, nullable=True
    )

    missing_skills: Mapped[list | None] = mapped_column(
        JSON, nullable=True
    )

    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    application_status: Mapped[str] = mapped_column(
        String(50), default="not_applied", nullable=False
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, nullable=False
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, onupdate=now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("url", name="uq_job_listings_url"),
        Index("ix_job_listings_published_at", "published_at"),
        Index("ix_job_listings_match_score", "match_score"),
        Index("ix_job_listings_application_status", "application_status"),
        Index("ix_job_listings_india_eligible", "is_india_eligible"),
    )



class JobDocument(Base):
    """Tailored resume + cover letter generated for one job."""

    __tablename__ = "job_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("job_listings.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    tailored: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cover_letter: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    tailored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cover_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResumeProfile(Base):
    """One editable base resume per account."""

    __tablename__ = "resume_profiles"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, nullable=False
    )
