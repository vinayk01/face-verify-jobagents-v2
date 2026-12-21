"""Scores a job against the resume profile.

The score answers one question: "how much of what this posting asks for is on my resume?"
It works from a vocabulary of DevOps/cloud terms, so it can also tell you which
terms the posting wants that your resume does not mention.
"""
import re
from datetime import datetime, timezone

# Groups of spellings that mean the same thing. The first spelling is the display name.
ALIAS_GROUPS = [
    ("kubernetes", "k8s"),
    ("ci/cd", "cicd", "ci cd", "continuous integration", "continuous delivery", "continuous deployment"),
    ("gitlab ci", "gitlab ci/cd", "gitlab-ci"),
    ("github actions", "gh actions"),
    ("route 53", "route53"),
    ("postgresql", "postgres"),
    ("aws", "amazon web services"),
    ("gcp", "google cloud"),
    ("infrastructure as code", "iac"),
    ("docker compose", "docker-compose"),
    ("secrets manager", "aws secrets manager"),
    ("rest api", "rest apis", "restful", "rest api integration"),
    ("elk", "elk stack"),
    ("golang",),
    ("amazon rds", "rds"),
    ("sre", "site reliability"),
    ("opentelemetry", "otel"),
    ("new relic", "newrelic"),
    ("azure devops", "azure pipelines"),
]

VOCAB = [
    # clouds + AWS services
    "aws", "azure", "gcp", "ec2", "vpc", "ecs", "fargate", "ecr", "alb", "iam", "s3", "amazon rds",
    "aurora", "dynamodb", "lambda", "cloudfront", "route 53", "sqs", "sns", "eventbridge", "cloudwatch",
    "cloudtrail", "kms", "secrets manager", "eks", "aks", "gke", "openshift", "rancher",
    # IaC / config
    "terraform", "terragrunt", "cloudformation", "pulumi", "cdk", "crossplane", "ansible", "chef",
    "puppet", "saltstack", "packer", "infrastructure as code",
    # containers / orchestration
    "docker", "docker compose", "kubernetes", "helm", "kustomize", "podman", "argocd", "flux", "gitops",
    "istio", "linkerd", "envoy", "service mesh",
    # CI/CD
    "ci/cd", "jenkins", "gitlab ci", "github actions", "circleci", "azure devops", "teamcity",
    "bitbucket pipelines", "maven", "gradle",
    # security
    "devsecops", "trivy", "sonarqube", "snyk", "vault", "consul", "rbac", "saml", "sso", "owasp",
    # observability
    "prometheus", "grafana", "datadog", "new relic", "splunk", "elk", "elasticsearch", "opentelemetry",
    "loki", "nagios", "pagerduty", "observability", "monitoring",
    # languages / OS
    "python", "bash", "shell scripting", "golang", "java", "powershell", "linux", "windows server",
    # data / messaging
    "postgresql", "mysql", "mongodb", "redis", "kafka", "rabbitmq",
    # practices
    "sre", "microservices", "rest api", "load balancing", "nginx", "haproxy", "incident response",
    "on-call", "chaos engineering", "disaster recovery", "high availability", "cost optimization",
]

_GROUP_OF = {}
for _g in ALIAS_GROUPS:
    for _form in _g:
        _GROUP_OF[_form] = _g


def forms(term):
    return _GROUP_OF.get(term, (term,))


def _regex(term):
    alts = "|".join(re.escape(f) for f in forms(term))
    return re.compile(r"(?<![a-z0-9])(?:" + alts + r")(?![a-z0-9])")


_REGEX = {t: _regex(t) for t in VOCAB}


def terms_in(text):
    """Vocabulary terms that appear in `text`, in vocabulary order."""
    low = (text or "").lower()
    return [t for t in VOCAB if _REGEX[t].search(low)]


def profile_text(profile):
    parts = [profile.get("summary", ""), profile.get("headline", "")]
    for group in profile.get("skills", []):
        parts.append(group.get("category", ""))
        parts.extend(group.get("items", []))
    for role in profile.get("experience", []):
        parts.append(role.get("title", ""))
        parts.extend(role.get("bullets", []))
    for project in profile.get("projects", []):
        parts.append(project.get("name", ""))
        parts.extend(project.get("bullets", []))
    return "\n".join(str(p) for p in parts if p)


def profile_terms(profile):
    return set(terms_in(profile_text(profile)))


def calculate_skill_match(job, profile):
    text = f"{job.get('title') or ''}\n{job.get('description') or ''}"
    wanted = terms_in(text)
    have = profile_terms(profile)
    matched = [t for t in wanted if t in have]
    missing = [t for t in wanted if t not in have]
    score = (len(matched) / len(wanted) * 100) if wanted else 50.0
    return {"skill_score": round(score, 2), "matched_skills": matched, "missing_skills": missing}


def calculate_role_match(job, profile):
    title = (job.get("title") or "").lower()
    roles = [r.lower() for r in profile.get("target_roles", [])]
    hit = [r for r in roles if r in title]
    return {"role_match": bool(hit), "matched_roles": hit}


_YEARS = [
    r"(\d+)\s*\+?\s*years?\s+(?:of\s+)?(?:relevant\s+|professional\s+|hands-on\s+)?experience",
    r"minimum\s+of\s+(\d+)\s+years?",
    r"at\s+least\s+(\d+)\s+years?",
    r"(\d+)\s*\+\s*years",
]


def check_experience_match(job, profile):
    text = f"{job.get('title') or ''} {job.get('description') or ''}".lower()
    required = None
    for pattern in _YEARS:
        m = re.search(pattern, text)
        if m:
            required = int(m.group(1))
            break
    if required is None:
        return {"experience_match": None, "required_years": None}
    have = float(profile.get("experience_years") or 0)
    # Allow one year of slack: postings usually say "5+" for "around 4-5".
    return {"experience_match": required <= have + 1, "required_years": required}


def calculate_freshness_score(job):
    published = job.get("published_at")
    if not published:
        return 0
    try:
        if isinstance(published, str):
            published = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - published).total_seconds() / 3600
    except (ValueError, TypeError):
        return 0
    if age < 0:
        return 0
    if age <= 24:
        return 100
    if age <= 72:
        return 75
    if age <= 168:
        return 50
    return 20


def calculate_job_match(job, profile):
    skills = calculate_skill_match(job, profile)
    role = calculate_role_match(job, profile)
    exp = check_experience_match(job, profile)
    fresh = calculate_freshness_score(job)

    role_score = 100 if role["role_match"] else 0
    exp_score = 100 if exp["experience_match"] is True else 50 if exp["experience_match"] is None else 0
    india = job.get("is_india_eligible")
    loc_score = 100 if india is True else 0 if india is False else 50

    final = (
        skills["skill_score"] * 0.40
        + role_score * 0.20
        + exp_score * 0.15
        + loc_score * 0.15
        + fresh * 0.10
    )
    return {
        "match_score": round(final, 2),
        "skill_score": skills["skill_score"],
        "matched_skills": skills["matched_skills"],
        "missing_skills": skills["missing_skills"],
        "role_match": role["role_match"],
        "experience_match": exp["experience_match"],
        "required_years": exp["required_years"],
        "freshness_score": fresh,
        "india_eligible": india,
    }
