"""Decides what a form field is. Pure functions, no browser, so they are easy to test.

Anything legal, personal or a judgement call is classified "leave" and is never filled:
work authorisation, sponsorship, salary, notice period, diversity questions, referral source, consent boxes.
"""
import re

LEAVE = re.compile(
    r"gender|race|racial|ethnic|veteran|disabilit|pronoun|sexual|orientation|religio|hispanic|latino|lgbt|"
    r"sponsor|visa|authori[sz]|legally|right to work|eligible to work|work permit|"
    r"salary|compensation|expected pay|pay expect|notice period|start date|available to start|"
    r"date of birth|\bdob\b|criminal|felony|convict|background check|"
    r"\breferr|how did you hear|where did you (hear|find)|"
    r"agree|consent|privacy|terms|gdpr|acknowledge|certify|i understand|signature",
    re.I,
)

RULES = [
    ("email", r"e-?mail"),
    ("phone", r"phone|mobile|telephone|contact number|cell"),
    ("first_name", r"first\s*name|given\s*name|forename|preferred (first )?name"),
    ("last_name", r"last\s*name|family\s*name|surname"),
    ("linkedin", r"linked\s*in"),
    ("github", r"git\s*hub"),
    ("website", r"website|portfolio|personal (site|url|page)"),
    ("current_company", r"current (company|employer|organi[sz]ation)|present employer"),
    ("current_title", r"current (job )?(title|role|position)"),
    ("years_experience", r"total years|years of (relevant |total |professional )?experience|years experience"),
    ("location", r"\bcity\b|current location|where are you (based|located)|location|address"),
    ("cover_letter", r"cover\s*letter|covering letter|letter of motivation"),
    ("full_name", r"\bfull\s*name|your name|legal name|^\W*name\b"),
]
_COMPILED = [(k, re.compile(p, re.I)) for k, p in RULES]
# "Company name", "Referrer name", "Manager name"...: a name, but not the applicant's own
_OTHER_NAME = re.compile(r"company|employer|organi[sz]ation|school|universit|college|\breferr|reference|manager|supervisor|emergency|spouse|friend|recruiter|institution|degree", re.I)
_RESUME = re.compile(r"resume|cv\b|curriculum", re.I)
_COVER = re.compile(r"cover", re.I)


def classify(label: str, name: str = "", ftype: str = "text", tag: str = "input") -> str:
    """Return a key from the applicant data, "resume", "cover_file", "leave", or "unknown"."""
    text = f"{label} {name}".strip()
    if ftype == "file":
        if _COVER.search(text):
            return "cover_file"
        return "resume"           # an unlabelled file input on an application form is the resume
    if ftype in ("checkbox", "radio"):
        return "leave"
    if LEAVE.search(text):
        return "leave"
    if ftype == "email":
        return "email"
    if ftype == "tel":
        return "phone"
    if re.search(r"\bname\b", text, re.I) and _OTHER_NAME.search(text):
        return "unknown"
    for key, rx in _COMPILED:
        if rx.search(text):
            if key == "cover_letter" and tag != "textarea":
                return "unknown"
            return key
    return "unknown"
