"""Checks that a job link still works before you spend time applying."""
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx

UA = {"User-Agent": "Mozilla/5.0 (compatible; JobAgent/1.0)"}


def is_public_http_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves to public addresses (no SSRF into the LAN)."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                return False
        return bool(infos)
    except (OSError, ValueError):
        return False


def check_link(url: str) -> dict:
    if not url or not url.startswith(("http://", "https://")):
        return {"alive": None, "status": None, "detail": "This job has no web link."}
    current = url
    try:
        with httpx.Client(timeout=12, headers=UA, follow_redirects=False) as client:
            for _ in range(4):
                if not is_public_http_url(current):
                    return {"alive": None, "status": None, "detail": "Link points to a non-public address; not checked."}
                resp = client.get(current)
                if resp.is_redirect and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                break
            else:
                return {"alive": None, "status": None, "detail": "Too many redirects."}
    except httpx.HTTPError as exc:
        return {"alive": False, "status": None, "detail": f"Could not reach the page ({type(exc).__name__})."}

    code = resp.status_code
    if code < 400:
        return {"alive": True, "status": code, "detail": f"Page is up (HTTP {code})."}
    if code in (401, 403, 429):
        return {"alive": None, "status": code, "detail": f"The site blocked the check (HTTP {code}). Open the link yourself."}
    return {"alive": False, "status": code, "detail": f"Page returned HTTP {code}. The posting may be closed."}
