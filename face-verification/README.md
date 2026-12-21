# FaceGuard AI + Job agent

Log in with your face, then use the **Job agent** to find remote DevOps / AWS / cloud jobs,
tailor your resume to each posting with your Ollama model, and track your applications.

```
browser -> nginx (frontend, :3000) -> FastAPI backend -> PostgreSQL
                                         |-> Ollama (your LLM machine)
                                         |-> public job boards (Remote OK, Arbeitnow, We Work Remotely, Himalayas)
```

## What it does

| Where | What |
|---|---|
| Login | Face login (one frame) or password + head-turn face check |
| Dashboard | Your existing AI assistant (now needs the face check too) |
| Job agent > Jobs | Postings refreshed every 6 hours, scored 0-100 against your resume, filterable |
| Job agent > a job | Check the link, tailor the resume, download the PDF, write a cover letter, open the posting, record that you applied |
| Job agent > Add a job | Paste any job description from anywhere and get the same tools |
| Job agent > My resume | Edit the base resume (pre-filled from your PDF). Scores update when you save |

**You always press Submit.** Job boards require applications on their own sites, and many forbid unattended bots.
The app prepares the tailored PDF and cover letter and tracks the status. For the form itself, the optional
**apply agent** (`../apply-agent/`) opens the posting on your computer, fills in your details, uploads the PDF,
and stops so you can review, answer the legal questions and submit. See `apply-agent/README.md`.

**Resume honesty.** Tailoring only reorders your skills and your current role's bullets, and the LLM only
rewrites the headline and summary. A summary containing a number or a technology that is not on your resume is
rejected and the base summary is kept. Skills the posting wants that you do not list are shown as "missing"
and are never added. Cover letters are checked the same way and show a warning for anything unsupported.

## First install

```bash
cd /opt/face-verification-docker/face-verification
./scripts/init-env.sh            # creates .env with fresh secrets (never overwrites an existing one)
docker compose up -d --build     # first start downloads the ~300 MB face model; give it a few minutes
docker compose logs -f backend   # wait for "Application startup complete"
```

Open http://localhost:3000, register (the first account can always register; later ones need
`ALLOW_REGISTRATION=true`), enrol your face, then open **Job agent** in the sidebar.

**The camera only works on `localhost` or HTTPS.** From another computer use a tunnel:
`ssh -L 3000:localhost:3000 user@server`, then browse to http://localhost:3000.

## Upgrading your existing install

```bash
cd /opt
cp -a face-verification-docker face-verification-docker.old     # backup, includes your .env
cp face-verification-docker/face-verification/.env /tmp/fv.env
unzip -o ~/face-verify-jobagent-v2.zip -d /opt                      # sudo apt install unzip if missing
cp /tmp/fv.env face-verification-docker/face-verification/.env
cd face-verification-docker/face-verification
docker compose up -d --build
```

Your users, face templates and chats are kept (the new tables are created automatically).
Keep the `DB_PASSWORD` you already use (the default was `face`); Postgres only reads it the first time the volume is created.

### Rotate the secrets (recommended)

The old `.env.example` in the public repo contained real-looking `JWT_SECRET` and `TEMPLATE_KEY` values.
If they match your running `.env`, replace them:

```bash
cd /opt/face-verification-docker/face-verification
sed -i "s|^JWT_SECRET=.*|JWT_SECRET=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(48)).decode())')|" .env
sed -i "s|^TEMPLATE_KEY=.*|TEMPLATE_KEY=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')|" .env
docker compose up -d
docker compose exec backend python -m app.admin reset-face you@example.com   # old face template cannot be decrypted with the new key
```

Then log in with your password and enrol your face again. Also scan your git history for the old values
(`gitleaks detect`) and do not commit `.env`.

## Ollama

The backend calls `OLLAMA_URL` (default `http://172.20.215.61:11434`, the address your old setup used).

```bash
# on the Ollama machine
ollama pull llama3.2:3b
# Ollama must listen on all interfaces: set OLLAMA_HOST=0.0.0.0 for the service, then restart it
# check from the backend container:
docker compose exec backend python -c "import httpx;print(httpx.get('http://172.20.215.61:11434/api/tags').json())"
```

Change `OLLAMA_URL` / `OLLAMA_MODEL` in `.env`, then `docker compose up -d`. `OLLAMA_CHAT_MODEL` lets the
dashboard chat use a smaller, faster model (for example `llama3.2:1b`). If Ollama is down, tailoring still
reorders your resume by keyword match and says so; only cover letters need the model.

## Security notes

- Every job and assistant endpoint needs the password session **and** a face check (valid for `FACE_TOKEN_TTL_SECONDS`).
- Replacing or deleting an enrolled face needs a fresh face check. If you are locked out, use the server-side commands below.
- Failed password and face logins are counted and lock out for 10 minutes; nginx also rate-limits `/api/auth/`.
- **One-frame face login can be fooled by a photo or a phone screen** (there is no liveness check). Set
  `FACE_LOGIN_ENABLED=false` to require password + head-turn verification instead.
- Set `MIN_BLUR_VAR` to about 20-40 once your camera works well, to reject blurry frames.
- Put HTTPS in front (Caddy, nginx with a certificate) before exposing this beyond your own machine.
- This is a single-owner app: the job list and its scores belong to the first account.

## Server-side recovery

```bash
docker compose exec backend python -m app.admin list-users
docker compose exec backend python -m app.admin reset-face you@example.com
docker compose exec backend python -m app.admin set-password you@example.com
```

## Settings (`.env`)

`JOB_REFRESH_HOURS` (6), `JOB_AGENT_ENABLED` (true), `MATCH_THRESHOLD` (0.40), `FACE_TOKEN_TTL_SECONDS` (3600),
`ALLOW_REGISTRATION` (false), `FACE_LOGIN_ENABLED` (true), `OLLAMA_*`. See `.env.example`.

## Layout

```
backend/app/main.py              auth, face, assistant
backend/app/job_agent/           search.py (boards), matcher.py (scoring), tailor.py (resume + letter),
                                 pdf.py, router.py (API), scheduler.py (refresh), verifier.py (link check),
                                 default_profile.json (your resume)
frontend/src/pages/Jobs.jsx      the Job agent page
../apply-agent/                  the apply assistant (runs on your computer, fills forms, never submits)
../ai-devops/                    the Docker monitor, unchanged (create its own venv: pip install -r requirements.txt)
```

## Troubleshooting

- **No jobs after start:** open Job agent and press *Refresh jobs*. Boards that fail are listed in the message.
- **"The language model is not reachable":** check `OLLAMA_URL`, that Ollama listens on 0.0.0.0, and that the model is pulled.
- **Tailoring takes a minute:** normal for a 3B model on a CPU.
- **Camera does not start:** use `http://localhost:3000` or HTTPS.
- **Backend cannot reach the database after changing `DB_PASSWORD`:** the password is fixed when the volume is created.
