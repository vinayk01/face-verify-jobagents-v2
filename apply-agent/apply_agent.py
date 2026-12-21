#!/usr/bin/env python3
"""Apply agent: opens a job's application page, fills in what it can, then STOPS.

It never presses Submit. You review the form, answer the questions it deliberately leaves
(work authorisation, salary, diversity, consent), solve any CAPTCHA, and submit yourself.

    python apply_agent.py apply_Acme_DevOps_Engineer.zip [more packs...]
"""
import argparse
import csv
import json
import re
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from fields import classify

HOME = Path.home() / ".apply-agent"
LOG = HOME / "applications.csv"
MIN_FIELDS = 3  # fewer fillable fields than this = probably not the form yet

JS_FIELDS = """
() => {
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
  const labelOf = el => {
    const parts = [];
    const al = el.getAttribute('aria-label'); if (al) parts.push(al);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) lb.split(' ').forEach(id => { const n = document.getElementById(id); if (n) parts.push(n.innerText); });
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) parts.push(l.innerText); }
    const wrap = el.closest('label'); if (wrap) parts.push(wrap.innerText);
    if (el.placeholder) parts.push(el.placeholder);
    if (!parts.length) {            // last resort: text of the nearest small container
      let c = el.parentElement;
      for (let i = 0; i < 3 && c; i++, c = c.parentElement) {
        const t = clean(c.innerText); if (t && t.length < 160) { parts.push(t); break; }
      }
    }
    return clean(parts.join(' '));
  };
  const out = [];
  document.querySelectorAll('input, textarea, select').forEach((el, i) => {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) return;
    if (type !== 'file' && !vis(el)) return;
    out.push({ i, tag: el.tagName.toLowerCase(), type, name: el.name || el.id || '',
      label: labelOf(el), required: el.required || el.getAttribute('aria-required') === 'true',
      value: el.value || '' });
  });
  return out;
}
"""


def log(msg=""):
    print(msg, flush=True)


# ---------------------------------------------------------------- pack
def load_pack(path, workdir):
    with zipfile.ZipFile(path) as z:
        z.extractall(workdir)
    d = Path(workdir)
    job = json.loads((d / "job.json").read_text())
    applicant = json.loads((d / "applicant.json").read_text())
    override = HOME / "applicant.json"      # optional: your own corrections, kept between runs
    if override.exists():
        applicant.update({k: v for k, v in json.loads(override.read_text()).items() if v})
    cover = (d / "cover_letter.txt").read_text() if (d / "cover_letter.txt").exists() else ""
    return job, applicant, d / "resume.pdf", cover


# ---------------------------------------------------------------- page helpers
def fields_in(frame):
    try:
        return frame.evaluate(JS_FIELDS)
    except Exception:
        return []


def best_frame(page):
    """The frame with the most fillable fields (application forms are often embedded iframes)."""
    best, count = page.main_frame, -1
    for fr in page.frames:
        n = sum(1 for f in fields_in(fr) if f["type"] not in ("checkbox", "radio"))
        if n > count:
            best, count = fr, n
    return best, count


def apply_target(page):
    for role in ("link", "button"):
        loc = page.get_by_role(role, name=re.compile(r"\bapply\b", re.I))
        for i in range(min(loc.count(), 6)):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    return None


def ats_adjust(page):
    """A few ATSs keep the form on a sub-page."""
    u = urlsplit(page.url)
    if "jobs.lever.co" in u.netloc and not u.path.rstrip("/").endswith("/apply"):
        page.goto(page.url.split("?")[0].rstrip("/") + "/apply")
    elif "jobs.ashbyhq.com" in u.netloc and not u.path.rstrip("/").endswith("/application"):
        page.goto(page.url.split("?")[0].rstrip("/") + "/application")


def find_form(ctx, page, hops=2):
    for _ in range(hops + 1):
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(1500)
        ats_adjust(page)
        page.wait_for_timeout(800)
        frame, n = best_frame(page)
        if n >= MIN_FIELDS:
            return page, frame
        target = apply_target(page)
        if not target:
            break
        log("  No form here yet; following the Apply link...")
        try:
            with ctx.expect_page(timeout=5000) as new:
                target.click()
            page = new.value
        except PWTimeout:
            pass  # it navigated inside the same tab
    return page, best_frame(page)[0]


# ---------------------------------------------------------------- filling
def fill_form(frame, applicant, resume, cover):
    filled, need_you, uploaded = [], [], []
    loc = frame.locator("input, textarea, select")
    for f in fields_in(frame):
        el = loc.nth(f["i"])
        label = f["label"] or f["name"] or f["type"]
        key = classify(f["label"], f["name"], f["type"], f["tag"])
        try:
            if key == "resume" and f["type"] == "file":
                el.set_input_files(str(resume))
                uploaded.append("Resume (PDF)")
            elif key == "cover_file":
                need_you.append(f"{label} (attach a cover letter file yourself; the letter is in the pack)")
            elif key == "cover_letter":
                if cover:
                    el.fill(cover); filled.append("Cover letter")
                else:
                    need_you.append(f"{label} (no cover letter in this pack)")
            elif key in applicant and f["tag"] != "select" and f["type"] not in ("checkbox", "radio", "file"):
                value = applicant.get(key)
                if value and not f["value"]:
                    el.fill(str(value)); filled.append(label[:50])
                elif not value and f["required"]:
                    need_you.append(f"{label} (not in your details)")
            elif f["required"] and f["type"] != "file":
                need_you.append(label[:80])
                el.evaluate("e => { e.style.outline = '3px solid #e5484d'; }")
            elif key == "leave":
                pass  # optional personal question: left alone
        except Exception as exc:
            need_you.append(f"{label[:60]} (could not fill: {type(exc).__name__})")
    return filled, need_you, uploaded


def has_captcha(page):
    return any(re.search(r"recaptcha|hcaptcha|turnstile|captcha", fr.url, re.I) for fr in page.frames)


# ---------------------------------------------------------------- one job
def run_job(ctx, pack, args):
    with tempfile.TemporaryDirectory() as tmp:
        job, applicant, resume, cover = load_pack(pack, tmp)
        log(f"\n=== {job['title']} at {job['company']} ===\n{job['url']}")
        if not re.match(r"^https?://", job["url"]):
            log("  This job has no web link. Skipping."); return
        page = ctx.new_page()
        try:
            page.goto(job["url"], wait_until="domcontentloaded", timeout=45000)
        except PWTimeout:
            log("  The page is slow to load; continuing anyway.")
        page, frame = find_form(ctx, page)
        filled, need_you, uploaded = fill_form(frame, applicant, resume, cover)

        log(f"  Filled {len(filled)} field(s): {', '.join(filled) or 'none'}")
        if uploaded:
            log(f"  Uploaded: {', '.join(uploaded)}")
        if not filled and not uploaded:
            log("  Could not find an application form (login wall, bot check, or an unusual layout).")
            log("  Apply by hand; the resume and cover letter are in the pack.")
        if need_you:
            log("  YOU need to handle (outlined in red where possible):")
            for n in dict.fromkeys(need_you):
                log(f"    - {n}")
        if has_captcha(page):
            log("  A CAPTCHA is on this page. Solve it yourself.")
        log("  Not touched on purpose: work authorisation, sponsorship, salary, diversity, consent boxes, Submit.")

        if args.yes:
            submitted = False
        else:
            input("\n  Review the form in the browser, finish it and press Submit yourself.\n  Then come back here and press Enter... ")
            submitted = input("  Did you submit the application? [y/N] ").strip().lower() == "y"
        HOME.mkdir(exist_ok=True)
        new = not LOG.exists()
        with LOG.open("a", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["when", "company", "title", "url", "submitted"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), job["company"], job["title"], job["url"], submitted])
        log("  Saved to " + str(LOG) + (". Now mark it Applied in the web app." if submitted else "."))
        page.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("packs", nargs="+", help="apply-pack zip(s) downloaded from the Job agent page")
    ap.add_argument("--headless", action="store_true", help="no visible browser (only for testing)")
    ap.add_argument("--yes", action="store_true", help="do not pause for review (only for testing)")
    args = ap.parse_args()

    HOME.mkdir(exist_ok=True)
    with sync_playwright() as p:
        # a persistent profile keeps your logins between runs, like a normal browser
        ctx = p.chromium.launch_persistent_context(str(HOME / "browser"), headless=args.headless, slow_mo=40,
                                                   viewport={"width": 1280, "height": 900})
        try:
            for pack in args.packs:
                run_job(ctx, pack, args)
        finally:
            ctx.close()


if __name__ == "__main__":
    sys.exit(main())
