"""The 'apply pack': everything the apply agent needs for one job, as a zip."""
import io
import json
import re
import zipfile


def _url(text: str) -> str:
    text = text.strip()
    return text if text.startswith("http") else "https://" + text


def applicant_from_profile(profile: dict, email: str) -> dict:
    """Split the resume's contact line ("+91 ... | City | github.com/x | linkedin.com/in/y") into fields."""
    phone = location = linkedin = github = website = ""
    for part in [p.strip() for p in profile.get("contact", "").split("|") if p.strip()]:
        low = part.lower()
        if "linkedin.com" in low:
            linkedin = _url(part)
        elif "github.com" in low:
            github = _url(part)
        elif re.search(r"\+?\d[\d\s().-]{7,}\d", part) and not re.search(r"[a-z]{3}", low):
            phone = part
        elif "." in part and " " not in part and "/" in part or low.startswith("www."):
            website = _url(part)
        elif not location:
            location = part
    words = profile["name"].split()
    current = profile["experience"][0] if profile.get("experience") else {}
    return {
        "full_name": profile["name"],
        "first_name": " ".join(words[:-1]) if len(words) > 1 else profile["name"],
        "last_name": words[-1] if len(words) > 1 else "",
        "email": email,
        "phone": phone,
        "location": location,
        "linkedin": linkedin,
        "github": github,
        "website": website,
        "current_company": current.get("company", ""),
        "current_title": current.get("title", ""),
        "years_experience": str(int(profile["experience_years"])) if profile.get("experience_years") else "",
    }


def build_pack(profile, email, job, resume_pdf: bytes, cover_letter: str | None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("resume.pdf", resume_pdf)
        if cover_letter:
            z.writestr("cover_letter.txt", cover_letter)
        z.writestr("job.json", json.dumps(job, indent=2))
        z.writestr("applicant.json", json.dumps(applicant_from_profile(profile, email), indent=2))
    return buf.getvalue()
