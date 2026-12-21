# Apply agent

Fills in job application forms for you, then **stops**. It never presses Submit.

```
Job agent page -> "Apply pack" (zip) -> apply_agent.py -> your browser, form pre-filled -> you review and submit
```

## What it does

1. Opens the job's link in a real Chrome-style browser window (it keeps its own profile, so sites you log in to stay logged in).
2. Follows the "Apply" link if it lands on a job board page instead of a form. Understands Lever and Ashby sub-pages and forms embedded in iframes (Greenhouse-style).
3. Fills name, email, phone, location, LinkedIn, GitHub, current company/title, years of experience, and the cover-letter box. Uploads the **tailored resume PDF**.
4. Prints what it filled and what **you** must handle, and outlines required leftovers in red.
5. Waits. You finish the form, solve any CAPTCHA, press Submit, then press Enter in the terminal. It logs the result to `~/.apply-agent/applications.csv`. Then mark the job **Applied** in the web app.

## What it deliberately leaves to you

Work authorisation, visa sponsorship, salary, notice period, diversity questions, "how did you hear about us", consent / privacy
checkboxes, free-text screening questions, CAPTCHAs, and the Submit button. These are legal or judgement calls, and many sites
treat unattended bot submissions as a terms-of-service violation. LinkedIn Easy Apply is not supported on purpose, for the same reason.

## Setup

Run it on a computer with a screen (your Windows laptop is simplest), not on the headless server.

**Windows (PowerShell)**
```powershell
cd path\to\apply-agent
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
python apply_agent.py "C:\Users\you\Downloads\apply_Acme_DevOps_Engineer.zip"
```

**WSL (needs Windows 11 with WSLg to show the browser)**
```bash
cd /opt/face-verification-docker/apply-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
sudo .venv/bin/playwright install-deps chromium
python apply_agent.py /mnt/c/Users/YOU/Downloads/apply_Acme_DevOps_Engineer.zip
```

You can pass several packs; it works through them one at a time and waits for you after each.

## Getting a pack

In the web app: open a job, tailor the resume (and write the cover letter if you want one in the form), then press **Apply pack** in the Apply section.

## Your details

The pack carries your name, phone, location, links and your login email, taken from your resume. To correct any of them for every run, create
`~/.apply-agent/applicant.json`, for example:

```json
{"first_name": "Vinay", "last_name": "Kommu", "email": "you@gmail.com"}
```

## Limits

- Tested here against mock forms (Greenhouse-style, Lever-style, iframe-embedded, job-board redirect, login wall), not against live company sites. Real forms vary, so check every field before you submit.
- Sites with bot protection or a login wall may not show a form. The agent says so and you apply by hand; the PDF and letter are in the pack.
- It will not guess answers to custom questions. Those stay empty and are listed for you.
