"""
FaceGuard AI - Remote DevOps Job Search
Sources: Remote OK, Arbeitnow, We Work Remotely, Himalayas.

The module returns normalized job dictionaries and preserves the public
search_jobs() interface used by the job-agent router.
"""

import asyncio
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

import feedparser
import httpx


# ---------------------------------------------------------------------------
# SOURCES
# ---------------------------------------------------------------------------

REMOTE_OK_API = "https://remoteok.com/api"
WE_WORK_REMOTELY_RSS = "https://weworkremotely.com/remote-jobs.rss"
ARBEITNOW_API = "https://www.arbeitnow.com/api/job-board-api"
HIMALAYAS_API = "https://himalayas.app/jobs/api/search"

HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
HTTP_HEADERS = {"User-Agent": "FaceGuardAI-JobAgent/1.0 (+job discovery)"}
HIMALAYAS_MAX_PAGES = 5
INDIA_UTC_OFFSET = 5.5


# ---------------------------------------------------------------------------
# ROLE MATCHING
# ---------------------------------------------------------------------------

DIRECT_DEVOPS_ROLE_TERMS = (
    "devops", "site reliability engineer", "site reliability",
    "sre engineer", "devsecops", "cloud operations engineer",
    "release engineer", "build and release engineer",
    "platform reliability engineer",
)

INFRASTRUCTURE_ROLE_TERMS = (
    "cloud engineer", "cloud infrastructure", "platform engineer",
    "infrastructure engineer", "production engineer",
)

EXCLUDED_TITLE_TERMS = (
    "director", "vice president", "vp ", "chief ", "head of ",
    "engineering manager", "people manager",
)

DEVOPS_SKILL_TERMS = (
    "aws", "terraform", "kubernetes", "docker", "jenkins",
    "gitlab ci", "github actions", "ansible", "eks", "ecs",
    "helm", "prometheus", "grafana", "ci/cd", "cloudformation",
    "azure", "gcp", "linux", "argocd", "istio", "ecr", "ec2",
    "vpc", "fargate", "rds", "cloudwatch",
)


def contains_term(text, term):
    pattern = r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])"
    return re.search(pattern, (text or "").lower()) is not None


def is_devops_job(title, tags=None, description=""):
    title_text = (title or "").strip().lower()

    if any(term in title_text for term in EXCLUDED_TITLE_TERMS):
        return False

    if any(contains_term(title_text, term) for term in DIRECT_DEVOPS_ROLE_TERMS):
        return True

    if any(contains_term(title_text, term) for term in INFRASTRUCTURE_ROLE_TERMS):
        if isinstance(tags, str):
            tags_text = tags
        else:
            tags_text = " ".join(str(tag) for tag in (tags or []))
        combined = f"{tags_text} {description or ''}"
        matches = sum(contains_term(combined, skill) for skill in DEVOPS_SKILL_TERMS)
        return matches >= 2

    return False


# ---------------------------------------------------------------------------
# DATE / FRESHNESS
# ---------------------------------------------------------------------------

def _parse_datetime(value):
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            # API timestamps are Unix seconds. Reject implausible values.
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        text = str(value).strip()
        if text.isdigit():
            return datetime.fromtimestamp(float(text), tz=timezone.utc)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def normalize_published_date(value):
    parsed = _parse_datetime(value)
    return parsed.isoformat() if parsed else None


def add_freshness(job, now=None):
    now = now or datetime.now(timezone.utc)
    published = _parse_datetime(job.get("published_at"))

    if published is None:
        job.update({
            "age_hours": None,
            "freshness_category": "Date Unavailable",
            "is_fresh_24h": False,
        })
        return job

    age_hours = max(0.0, (now - published).total_seconds() / 3600.0)
    if age_hours <= 24:
        category = "Fresh - Last 24 Hours"
    elif age_hours <= 24 * 7:
        category = "Recent - Last 7 Days"
    else:
        category = "Older Jobs"

    job.update({
        "age_hours": round(age_hours, 2),
        "freshness_category": category,
        "is_fresh_24h": age_hours <= 24,
    })
    return job


# ---------------------------------------------------------------------------
# LOCATION / INDIA ELIGIBILITY
# ---------------------------------------------------------------------------

INDIA_TERMS = (
    "india", "remote india", "india remote", "anywhere in india",
)
WORLDWIDE_TERMS = (
    "worldwide", "global remote", "remote anywhere",
    "anywhere in the world", "work from anywhere",
)
RESTRICTED_COUNTRY_TERMS = (
    "us only", "usa only", "united states only", "canada only",
    "uk only", "united kingdom only", "germany only",
    "deutschland", "europe only", "eu only",
)
INDIA_COUNTRY_NAMES = {"india", "in"}


def classify_location(location):
    text = (location or "").lower().strip()
    if any(term in text for term in INDIA_TERMS):
        return "India Remote"
    if any(term in text for term in WORLDWIDE_TERMS):
        return "Worldwide"
    if any(term in text for term in RESTRICTED_COUNTRY_TERMS):
        return "Country Restricted"
    return "Needs Location Verification"


def _india_timezone_allowed(timezone_limits):
    if not timezone_limits:
        return True
    for offset in timezone_limits:
        try:
            if abs(float(offset) - INDIA_UTC_OFFSET) < 0.01:
                return True
        except (TypeError, ValueError):
            continue
    return False


def normalize_job(
    title,
    company,
    location,
    url,
    description="",
    source="Unknown",
    published_at=None,
    is_remote=None,
    location_restrictions=None,
    timezone_restrictions=None,
    salary_min=None,
    salary_max=None,
    salary_currency=None,
    salary_period=None,
):
    # Keep None distinct from []: Himalayas [] explicitly means no country
    # restriction (worldwide); None means the source did not provide data.
    restrictions_provided = location_restrictions is not None
    restrictions = location_restrictions or []
    if isinstance(restrictions, str):
        restrictions = [restrictions]

    timezone_limits = timezone_restrictions or []
    if isinstance(timezone_limits, (int, float, str)):
        timezone_limits = [timezone_limits]

    countries = {
        str(country).strip().lower()
        for country in restrictions
        if country is not None
    }
    india_timezone_ok = _india_timezone_allowed(timezone_limits)

    india_eligible = None
    if restrictions_provided:
        if countries.intersection(INDIA_COUNTRY_NAMES):
            india_eligible = india_timezone_ok
        elif not countries:
            # Empty Himalayas locationRestrictions means worldwide.
            india_eligible = india_timezone_ok
        else:
            india_eligible = False

    if india_eligible is True:
        category = "India Remote"
    elif india_eligible is False and restrictions_provided and not india_timezone_ok:
        category = "Remote - Timezone Restricted"
    elif india_eligible is False:
        category = "Country Restricted"
    elif any(term in (location or "").lower() for term in WORLDWIDE_TERMS):
        category = "Worldwide"
    elif is_remote is False:
        category = "Not Remote"
    elif is_remote is True:
        category = "Remote - Needs Verification"
    else:
        category = classify_location(location)

    if india_eligible is True:
        verification_status = "Source Eligibility Listed"
    elif india_eligible is False:
        verification_status = "India Not Eligible"
    else:
        verification_status = "India Eligibility Not Confirmed"

    return {
        "title": title or "Unknown",
        "company": company or "Unknown",
        "location": location or "Not specified",
        "remote_category": category,
        "is_remote": is_remote,
        "is_india_eligible": india_eligible,
        "location_restrictions": restrictions,
        "timezone_restrictions": timezone_limits,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": salary_currency,
        "salary_period": salary_period,
        "url": url,
        "description": description or "",
        "source": source,
        "published_at": normalize_published_date(published_at),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "verification_status": verification_status,
    }


# ---------------------------------------------------------------------------
# SOURCE FETCHERS
# ---------------------------------------------------------------------------

async def fetch_remote_ok(client):
    response = await client.get(REMOTE_OK_API)
    response.raise_for_status()
    data = response.json()
    jobs = []

    # Remote OK's first array element can be metadata rather than a job.
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        title = item.get("position", "")
        description = item.get("description", "")
        if not is_devops_job(title, item.get("tags"), description):
            continue
        jobs.append(normalize_job(
            title=title,
            company=item.get("company"),
            location=item.get("location"),
            url=item.get("url"),
            description=description,
            source="Remote OK",
            published_at=item.get("date"),
            is_remote=True,
        ))
    return jobs


async def fetch_arbeitnow(client):
    response = await client.get(ARBEITNOW_API)
    response.raise_for_status()
    data = response.json()
    jobs = []

    for item in data.get("data", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        title = item.get("title", "")
        description = item.get("description", "")
        if not is_devops_job(title, item.get("tags"), description):
            continue
        jobs.append(normalize_job(
            title=title,
            company=item.get("company_name"),
            location=item.get("location"),
            url=item.get("url"),
            description=description,
            source="Arbeitnow",
            published_at=item.get("created_at"),
            is_remote=item.get("remote"),
        ))
    return jobs


async def fetch_weworkremotely(client):
    response = await client.get(WE_WORK_REMOTELY_RSS)
    response.raise_for_status()
    feed = feedparser.parse(response.text)
    jobs = []

    for item in feed.entries:
        title = item.get("title", "")
        description = item.get("summary", "")
        if not is_devops_job(title, description=description):
            continue
        company = title.split(":", 1)[0] if ":" in title else "Unknown"
        jobs.append(normalize_job(
            title=title,
            company=company,
            location="Remote - Eligibility needs verification",
            url=item.get("link"),
            description=description,
            source="We Work Remotely",
            published_at=item.get("published") or item.get("updated"),
            is_remote=True,
        ))
    return jobs


async def fetch_himalayas(client):
    jobs = []
    for page in range(1, HIMALAYAS_MAX_PAGES + 1):
        params = {"q": "devops", "country": "IN", "sort": "recent", "page": page}
        response = await client.get(HIMALAYAS_API, params=params)
        response.raise_for_status()
        data = response.json()
        page_jobs = data.get("jobs", []) if isinstance(data, dict) else []
        if not page_jobs:
            break

        for item in page_jobs:
            if not isinstance(item, dict):
                continue
            title = item.get("title", "")
            description = item.get("description", "")
            tags = (item.get("categories") or []) + (item.get("parentCategories") or [])
            if not is_devops_job(title, tags, description):
                continue

            jobs.append(normalize_job(
                title=title,
                company=item.get("companyName"),
                location="Remote",
                url=item.get("applicationLink") or item.get("guid"),
                description=description,
                source="Himalayas",
                published_at=item.get("pubDate"),
                is_remote=True,
                location_restrictions=item.get("locationRestrictions", []),
                timezone_restrictions=item.get("timezoneRestrictions", []),
                salary_min=item.get("minSalary"),
                salary_max=item.get("maxSalary"),
                salary_currency=item.get("currency"),
                salary_period=item.get("salaryPeriod"),
            ))
    return jobs


# ---------------------------------------------------------------------------
# DEDUPLICATION / SEARCH
# ---------------------------------------------------------------------------

def _canonical_url(url):
    if not url:
        return None
    try:
        parts = urlsplit(str(url).strip())
        if not parts.scheme or not parts.netloc:
            return str(url).strip().rstrip("/").lower()
        # Remove tracking query and fragment for cross-source deduplication.
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))
    except (TypeError, ValueError):
        return str(url).strip().lower()


def _job_sort_key(job):
    freshness_order = {
        "Fresh - Last 24 Hours": 0,
        "Recent - Last 7 Days": 1,
        "Older Jobs": 2,
        "Date Unavailable": 3,
    }
    location_order = {
        "India Remote": 0,
        "Worldwide": 1,
        "Remote - Needs Verification": 2,
        "Remote - Timezone Restricted": 3,
        "Needs Location Verification": 4,
        "Country Restricted": 5,
        "Not Remote": 6,
    }
    return (
        freshness_order.get(job.get("freshness_category"), 4),
        location_order.get(job.get("remote_category"), 7),
        job.get("age_hours") if job.get("age_hours") is not None else float("inf"),
        (job.get("title") or "").lower(),
    )


async def search_jobs():
    """Fetch, normalize, deduplicate and rank jobs from all configured sources."""
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
        headers=HTTP_HEADERS,
    ) as client:
        source_functions = [
            ("Remote OK", fetch_remote_ok(client)),
            ("Arbeitnow", fetch_arbeitnow(client)),
            ("We Work Remotely", fetch_weworkremotely(client)),
            ("Himalayas", fetch_himalayas(client)),
        ]
        results = await asyncio.gather(
            *(task for _, task in source_functions),
            return_exceptions=True,
        )

    jobs = []
    errors = []
    source_counts = {}

    for (source_name, _), result in zip(source_functions, results):
        if isinstance(result, BaseException):
            errors.append(f"{source_name}: {type(result).__name__}: {result}")
            source_counts[source_name] = 0
            continue
        source_counts[source_name] = len(result)
        jobs.extend(result)

    # Deduplicate by canonical application/listing URL. Prefer the first
    # source result, retaining the original application URL in the job record.
    unique_jobs = {}
    for job in jobs:
        key = _canonical_url(job.get("url"))
        if not key:
            continue
        if key not in unique_jobs:
            unique_jobs[key] = job

    now = datetime.now(timezone.utc)
    final_jobs = [add_freshness(job, now) for job in unique_jobs.values()]
    final_jobs.sort(key=_job_sort_key)

    location_categories = (
        "India Remote",
        "Worldwide",
        "Remote - Needs Verification",
        "Remote - Timezone Restricted",
        "Needs Location Verification",
        "Country Restricted",
        "Not Remote",
    )
    location_summary = {category: 0 for category in location_categories}
    freshness_summary = {
        "Fresh - Last 24 Hours": 0,
        "Recent - Last 7 Days": 0,
        "Older Jobs": 0,
        "Date Unavailable": 0,
    }

    for job in final_jobs:
        category = job.get("remote_category")
        location_summary[category] = location_summary.get(category, 0) + 1
        fresh = job.get("freshness_category")
        freshness_summary[fresh] = freshness_summary.get(fresh, 0) + 1

    return {
        "total_jobs": len(final_jobs),
        "jobs": final_jobs,
        "source_errors": errors,
        "source_counts": source_counts,
        "location_summary": location_summary,
        "freshness_summary": freshness_summary,
        "fresh_jobs_24h": freshness_summary["Fresh - Last 24 Hours"],
        "searched_at": now.isoformat(),
    }

