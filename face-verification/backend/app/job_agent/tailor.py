"""Resume tailoring + cover letters.

Honesty rules (enforced in code, not only in the prompt):
  * Ranking, reordering and keyword matching are deterministic.
  * The LLM only writes the headline, the summary and the cover letter.
  * An LLM summary is rejected if it contains a number or a technology that is not on
    the resume, and the base summary is used instead.
  * Technologies the job wants but the resume lacks are reported as "missing" and are
    never added to the resume.
"""
import copy
import re
from datetime import datetime, timezone

from .. import llm
from . import matcher
from .profile import flat_skills

JD_LIMIT = 3500


def _score(piece, wanted):
    found = set(matcher.terms_in(piece))
    return sum(1 for t in wanted if t in found)


def _rank(items, key, wanted):
    """Stable sort: most relevant first, original order kept for ties."""
    scored = [(-_score(key(x), wanted), i, x) for i, x in enumerate(items)]
    return [x for _, _, x in sorted(scored, key=lambda t: (t[0], t[1]))]


def _numbers(text):
    return set(re.findall(r"\d+", text or ""))


def claims_check(text, profile, missing_terms):
    """Return a list of problems: numbers or technologies not backed by the resume."""
    blob = matcher.profile_text(profile)
    problems = []
    unknown = sorted(_numbers(text) - _numbers(blob))
    if unknown:
        problems.append("numbers not on your resume: " + ", ".join(unknown))
    present = set(matcher.terms_in(text))
    bad = [t for t in missing_terms if t in present]
    if bad:
        problems.append("technologies not on your resume: " + ", ".join(bad))
    return problems


def tailor(profile, job=None, use_ai=True):
    """Build the tailored resume. `job` is a dict with title/company/description (or None)."""
    job = job or {}
    jd_text = f"{job.get('title') or ''}\n{job.get('description') or ''}"
    wanted = matcher.terms_in(jd_text)
    have = matcher.profile_terms(profile)
    matched = [t for t in wanted if t in have]
    missing = [t for t in wanted if t not in have]

    resume = copy.deepcopy(profile)

    # skills: most relevant categories first, most relevant items first inside each
    for group in resume["skills"]:
        group["items"] = _rank(group["items"], lambda s: s, wanted)
    resume["skills"] = _rank(
        resume["skills"], lambda g: g["category"] + " " + " ".join(g["items"]), wanted
    )
    # current role: most relevant bullets first (nothing is removed or reworded)
    if resume["experience"]:
        cur = resume["experience"][0]
        cur["bullets"] = _rank(cur["bullets"], lambda b: b, wanted)
    resume["projects"] = _rank(
        resume["projects"], lambda p: p["name"] + " " + " ".join(p["bullets"]), wanted
    )

    note = None
    used_ai = False
    if use_ai and job:
        try:
            ai = _ai_headline_summary(profile, resume, job, matched, missing)
            problems = claims_check(ai["headline"] + " " + ai["summary"], profile, missing)
            if problems:
                note = "AI summary was rejected (" + "; ".join(problems) + "); base summary kept."
            else:
                resume["headline"], resume["summary"] = ai["headline"], ai["summary"]
                used_ai = True
        except llm.LLMError as exc:
            note = f"AI unavailable ({exc}); resume was reordered by keyword match only."
        except (KeyError, TypeError, ValueError) as exc:
            note = f"AI returned an unusable answer ({exc}); base summary kept."

    return {
        "resume": resume,
        "matched": matched,
        "missing": missing,
        "used_ai": used_ai,
        "ai_note": note,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


_SYS_SUMMARY = (
    "You rewrite the headline and summary of a resume for one specific job. "
    "Use ONLY the facts under CANDIDATE FACTS. Never mention a tool, employer, certification or number "
    "that is not listed there, and never claim experience with anything under NOT ON RESUME. "
    "Do not write 'I'. Summary: 2-3 sentences, under 80 words. Headline: a short job-title line, under 12 words. "
    'Reply with JSON only: {"headline": "...", "summary": "..."}'
)


def _ai_headline_summary(profile, resume, job, matched, missing):
    facts = (
        f"Base summary: {profile['summary']}\n"
        f"Skills: {', '.join(flat_skills(profile))}\n"
        "Recent work:\n- " + "\n- ".join(resume["experience"][0]["bullets"][:6] if resume["experience"] else [])
    )
    user = (
        f"JOB TITLE: {job.get('title')}\nCOMPANY: {job.get('company')}\n"
        f"JOB DESCRIPTION:\n{(job.get('description') or '')[:JD_LIMIT]}\n\n"
        f"CANDIDATE FACTS:\n{facts}\n\n"
        f"NOT ON RESUME: {', '.join(missing) or 'none'}"
    )
    data = llm.chat_json(_SYS_SUMMARY, user, options={"num_predict": 350})
    headline = str(data["headline"]).strip().strip('"')
    summary = str(data["summary"]).strip()
    if not (5 <= len(headline) <= 110):
        raise ValueError("headline length")
    if not (80 <= len(summary) <= 700):
        raise ValueError("summary length")
    return {"headline": headline, "summary": summary}


_SYS_LETTER = (
    "You write short, specific cover letters. Use ONLY the facts under CANDIDATE FACTS. "
    "Never invent employers, numbers, tools, certifications or achievements. "
    "150-220 words, plain text, no markdown. Start with 'Dear Hiring Team,' and end with 'Sincerely,' "
    "followed by the candidate's name. Mention 2-3 of the candidate's real strengths that match the job, "
    "and say the candidate is based in India and looking for a remote role."
)


def cover_letter(profile, job, tailored):
    resume = tailored["resume"]
    missing = tailored["missing"]
    bullets = (resume["experience"][0]["bullets"][:5]) if resume["experience"] else []
    user = (
        f"JOB TITLE: {job.get('title')}\nCOMPANY: {job.get('company')}\n"
        f"JOB DESCRIPTION:\n{(job.get('description') or '')[:JD_LIMIT]}\n\n"
        f"CANDIDATE FACTS:\nName: {profile['name']}\nSummary: {profile['summary']}\n"
        f"Skills: {', '.join(flat_skills(profile))}\nRecent work:\n- " + "\n- ".join(bullets)
        + f"\n\nNOT ON RESUME (do not claim): {', '.join(missing) or 'none'}"
    )
    text = llm.chat_text(
        [{"role": "system", "content": _SYS_LETTER}, {"role": "user", "content": user}],
        options={"num_predict": 450, "temperature": 0.4},
    )
    text = re.sub(r"^```\w*\n?|```$", "", text.strip()).strip()
    warnings = claims_check(text, profile, missing)
    return {"text": text, "warnings": warnings}
