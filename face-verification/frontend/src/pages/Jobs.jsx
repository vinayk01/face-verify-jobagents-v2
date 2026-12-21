import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, apiBlob, saveBlob, session } from "../api";
import "./jobs.css";

const STATUS = {
  not_applied: "Not applied",
  saved: "Saved",
  applied: "Applied",
  interview: "Interview",
  offer: "Offer",
  rejected: "Rejected",
  skipped: "Skipped",
};

function ageText(h) {
  if (h == null) return "date unknown";
  if (h < 1) return "just now";
  if (h < 24) return `${Math.round(h)}h ago`;
  const d = Math.round(h / 24);
  return d === 1 ? "1 day ago" : `${d} days ago`;
}

function salaryText(j) {
  if (!j.salary_min && !j.salary_max) return "";
  const cur = j.salary_currency || "";
  const fmt = (n) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
  const range = j.salary_min && j.salary_max ? `${fmt(j.salary_min)}–${fmt(j.salary_max)}` : fmt(j.salary_min || j.salary_max);
  return `${cur} ${range}${j.salary_period ? ` / ${j.salary_period}` : ""}`.trim();
}

function indiaText(j) {
  if (j.is_india_eligible === true) return "Open to India";
  if (j.is_india_eligible === false) return "Excludes India";
  return "India eligibility not confirmed";
}

// Turns an API error into a message, and sends the person back to the face scan when the check has expired.
function useGuard() {
  const nav = useNavigate();
  return useCallback((e) => {
    if (e.status === 401 || (e.status === 403 && e.message === "face_verification_required")) {
      session.faceToken = null;
      nav("/scan");
      return "Your face check expired. Scan your face again.";
    }
    return e.message;
  }, [nav]);
}

function copyText(text, el) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  // plain http on a LAN address has no clipboard API; fall back to selecting the text
  el?.focus();
  el?.select();
  document.execCommand("copy");
  return Promise.resolve();
}

export default function Jobs() {
  const nav = useNavigate();
  const guard = useGuard();
  const [tab, setTab] = useState("jobs");
  const [summary, setSummary] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [note, setNote] = useState("");
  const poll = useRef(null);

  const loadSummary = useCallback(async () => {
    try {
      const s = await api("/jobs/summary");
      setSummary(s);
      return s;
    } catch (e) {
      setNote(guard(e));
      return null;
    }
  }, [guard]);

  useEffect(() => {
    loadSummary();
    return () => clearInterval(poll.current);
  }, [loadSummary]);

  async function refresh() {
    setNote("Fetching new postings. This takes about half a minute.");
    try {
      await api("/jobs/refresh", { method: "POST" });
    } catch (e) {
      setNote(guard(e));
      return;
    }
    clearInterval(poll.current);
    let tries = 0;
    poll.current = setInterval(async () => {
      tries += 1;
      const s = await loadSummary();
      if ((s && !s.refreshing) || tries > 60) {
        clearInterval(poll.current);
        const last = s?.last_refresh;
        const failed = (last?.source_errors || []).length ? ` Some boards failed: ${last.source_errors.join("; ")}` : "";
        setNote(last?.error ? `Refresh failed: ${last.error}` : `Done. ${last?.new ?? 0} new postings.${failed}`);
        setReloadKey((k) => k + 1);
      }
    }, 3000);
  }

  function logout() {
    session.clear();
    nav("/");
  }

  const by = summary?.by_status || {};

  return (
    <div className="ja">
      <header className="ja-top">
        <button className="ja-link" onClick={() => nav("/dashboard")}>← Dashboard</button>
        <h1>Job agent</h1>
        <div className="ja-stats" aria-live="polite">
          {summary && (
            <>
              <span><b>{summary.total}</b> jobs</span>
              <span><b>{summary.fresh_24h}</b> posted today</span>
              <span><b>{by.applied || 0}</b> applied</span>
              <span><b>{by.interview || 0}</b> interviewing</span>
            </>
          )}
        </div>
        <div className="ja-top-actions">
          <button className="ja-btn" onClick={refresh} disabled={summary?.refreshing}>
            {summary?.refreshing ? "Refreshing…" : "Refresh jobs"}
          </button>
          <button className="ja-link" onClick={logout}>Log out</button>
        </div>
      </header>

      {note && <p className="ja-note" role="status">{note}</p>}

      <nav className="ja-tabs" aria-label="Job agent sections">
        {[["jobs", "Jobs"], ["add", "Add a job"], ["resume", "My resume"]].map(([id, label]) => (
          <button key={id} className={tab === id ? "on" : ""} onClick={() => setTab(id)} aria-current={tab === id}>
            {label}
          </button>
        ))}
      </nav>

      {tab === "jobs" && (
        <JobBrowser
          reloadKey={reloadKey}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onTrackerChange={loadSummary}
          empty={summary && summary.total === 0 && !summary.refreshing}
          onRefresh={refresh}
          guard={guard}
        />
      )}
      {tab === "add" && (
        <AddJob
          guard={guard}
          onCreated={(job) => {
            setSelectedId(job.id);
            setReloadKey((k) => k + 1);
            loadSummary();
            setTab("jobs");
          }}
        />
      )}
      {tab === "resume" && <ResumeEditor guard={guard} onSaved={() => setReloadKey((k) => k + 1)} />}
    </div>
  );
}

/* ------------------------------------------------------------------ jobs */

function JobBrowser({ reloadKey, selectedId, onSelect, onTrackerChange, empty, onRefresh, guard }) {
  const [f, setF] = useState({ q: "", status: "", minScore: 0, indiaOk: true, freshOnly: false, sort: "score" });
  const [dq, setDq] = useState("");
  const [limit, setLimit] = useState(40);
  const [data, setData] = useState({ total: 0, jobs: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const detailRef = useRef(null);

  useEffect(() => {
    const t = setTimeout(() => setDq(f.q), 300);
    return () => clearTimeout(t);
  }, [f.q]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const params = new URLSearchParams({
      q: dq, status: f.status, min_score: String(f.minScore), india_ok: String(f.indiaOk),
      fresh_only: String(f.freshOnly), sort: f.sort, limit: String(limit), offset: "0",
    });
    api(`/jobs?${params}`)
      .then((d) => { if (!cancelled) { setData(d); setError(""); } })
      .catch((e) => { if (!cancelled) setError(guard(e)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [dq, f.status, f.minScore, f.indiaOk, f.freshOnly, f.sort, limit, reloadKey, guard]);

  const set = (patch) => { setLimit(40); setF((o) => ({ ...o, ...patch })); };

  function patchRow(job) {
    setData((d) => ({ ...d, jobs: d.jobs.map((j) => (j.id === job.id ? { ...j, ...job } : j)) }));
    onTrackerChange();
  }

  function pick(id) {
    onSelect(id);
    if (window.innerWidth < 960) setTimeout(() => detailRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
  }

  return (
    <div className="ja-split">
      <section className="ja-list" aria-label="Jobs">
        <div className="ja-filters">
          <input
            type="search" placeholder="Search title, company or skill" value={f.q}
            onChange={(e) => set({ q: e.target.value })} aria-label="Search jobs"
          />
          <div className="ja-row">
            <label>Sort
              <select value={f.sort} onChange={(e) => set({ sort: e.target.value })}>
                <option value="score">Best match</option>
                <option value="new">Newest</option>
              </select>
            </label>
            <label>Match
              <select value={f.minScore} onChange={(e) => set({ minScore: Number(e.target.value) })}>
                <option value={0}>Any</option>
                <option value={40}>40+</option>
                <option value={60}>60+</option>
                <option value={80}>80+</option>
              </select>
            </label>
            <label>Status
              <select value={f.status} onChange={(e) => set({ status: e.target.value })}>
                <option value="">All</option>
                {Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </label>
          </div>
          <div className="ja-row">
            <label className="ja-check"><input type="checkbox" checked={f.indiaOk} onChange={(e) => set({ indiaOk: e.target.checked })} /> Hide jobs that exclude India</label>
            <label className="ja-check"><input type="checkbox" checked={f.freshOnly} onChange={(e) => set({ freshOnly: e.target.checked })} /> Posted in the last 24 hours</label>
          </div>
        </div>

        {error && <p className="ja-err" role="alert">{error}</p>}

        {empty ? (
          <div className="ja-empty">
            <p>No jobs yet. The first fetch runs shortly after the server starts, or you can start it now.</p>
            <button className="ja-btn" onClick={onRefresh}>Fetch jobs now</button>
          </div>
        ) : (
          <>
            <p className="ja-count">{loading ? "Loading…" : `${data.total} job${data.total === 1 ? "" : "s"}`}</p>
            <ul className="ja-rows">
              {data.jobs.map((j) => (
                <li key={j.id}>
                  <button className={`ja-job ${j.id === selectedId ? "on" : ""}`} onClick={() => pick(j.id)}>
                    <span className="ja-job-main">
                      <span className="ja-job-title">{j.title}</span>
                      <span className="ja-job-sub">{j.company} · {j.source}</span>
                      <span className="ja-job-sub">{indiaText(j)} · {ageText(j.age_hours)}</span>
                    </span>
                    <span className="ja-job-side">
                      <span className="ja-score-num">{Math.round(j.match_score ?? 0)}</span>
                      <span className="ja-bar" aria-hidden="true"><i style={{ width: `${Math.min(100, j.match_score ?? 0)}%` }} /></span>
                      {j.application_status !== "not_applied" && (
                        <span className={`ja-badge s-${j.application_status}`}>{STATUS[j.application_status]}</span>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {data.jobs.length < data.total && (
              <button className="ja-btn ghost" onClick={() => setLimit((l) => l + 40)}>Show more</button>
            )}
          </>
        )}
      </section>

      <section className="ja-detail" ref={detailRef} aria-label="Job details">
        {selectedId ? (
          <JobDetail key={selectedId} jobId={selectedId} guard={guard} onChange={patchRow} onDeleted={() => { onSelect(null); onTrackerChange(); }} />
        ) : (
          <p className="ja-placeholder">Pick a job to see how well it matches your resume, tailor your resume for it, and apply.</p>
        )}
      </section>
    </div>
  );
}

/* ---------------------------------------------------------------- detail */

function JobDetail({ jobId, guard, onChange, onDeleted }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [link, setLink] = useState(null);
  const [opened, setOpened] = useState(false);
  const [cover, setCover] = useState("");
  const [warnings, setWarnings] = useState([]);
  const [notes, setNotes] = useState("");
  const [copied, setCopied] = useState(false);
  const coverRef = useRef(null);

  useEffect(() => {
    api(`/jobs/${jobId}`)
      .then((j) => {
        setJob(j);
        setCover(j.cover_letter || "");
        setWarnings(j.cover_warnings || []);
        setNotes(j.notes || "");
      })
      .catch((e) => setError(guard(e)));
  }, [jobId, guard]);

  async function run(name, fn) {
    setBusy(name);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(guard(e));
    } finally {
      setBusy("");
    }
  }

  const merge = (patch) => setJob((j) => ({ ...j, ...patch }));

  const checkLink = () => run("link", async () => setLink(await api(`/jobs/${jobId}/check-link`, { method: "POST" })));

  const tailor = () => run("tailor", async () => {
    const t = await api(`/jobs/${jobId}/tailor`, { method: "POST" });
    merge({ tailored: t, has_resume: true });
    onChange({ id: jobId, has_resume: true });
  });

  const download = () => run("pdf", async () => saveBlob(await apiBlob(`/jobs/${jobId}/resume.pdf`)));

  const downloadPack = () => run("pack", async () => saveBlob(await apiBlob(`/jobs/${jobId}/apply-pack.zip`)));

  const writeCover = () => run("cover", async () => {
    const r = await api(`/jobs/${jobId}/cover-letter`, { method: "POST" });
    setCover(r.text);
    setWarnings(r.warnings);
    onChange({ id: jobId, has_cover_letter: true });
  });

  const save = (patch) => run("save", async () => {
    const u = await api(`/jobs/${jobId}`, { method: "PATCH", json: patch });
    merge({ application_status: u.application_status, notes: u.notes });
    onChange({ id: jobId, application_status: u.application_status });
  });

  const remove = () => run("delete", async () => {
    if (!window.confirm("Delete this job from your list?")) return;
    await api(`/jobs/${jobId}`, { method: "DELETE" });
    onDeleted();
  });

  async function copy() {
    await copyText(cover, coverRef.current);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  if (!job) return <p className="ja-placeholder">{error || "Loading…"}</p>;

  const t = job.tailored;
  const hasLink = /^https?:\/\//.test(job.url);
  const applied = job.application_status === "applied";
  const salary = salaryText(job);

  return (
    <article>
      <header className="ja-d-head">
        <h2>{job.title}</h2>
        <p>{job.company} · {job.source} · {job.location}</p>
        <p className="muted">{indiaText(job)} · posted {ageText(job.age_hours)}{salary ? ` · ${salary}` : ""}</p>
      </header>

      {error && <p className="ja-err" role="alert">{error}</p>}

      <section className="ja-block">
        <h3>How it matches your resume</h3>
        <div className="ja-match">
          <span className="ja-match-num">{Math.round(job.match_score ?? 0)}</span>
          <span className="ja-bar big" aria-hidden="true"><i style={{ width: `${Math.min(100, job.match_score ?? 0)}%` }} /></span>
        </div>
        <p className="muted small">Skills asked for that your resume has</p>
        <Chips items={job.matched_skills} kind="ok" none="None of the tracked skills appear in this posting." />
        <p className="muted small">Asked for, but not on your resume</p>
        <Chips items={job.missing_skills} kind="warn" none="Nothing missing." />
        {job.missing_skills.length > 0 && (
          <p className="muted small">Add these to your resume only if you really have the experience. The tailored resume never adds them for you.</p>
        )}
      </section>

      <section className="ja-block">
        <h3>Apply</h3>
        <ol className="ja-steps">
          <li className={link ? "done" : ""}>
            <div>
              <b>Check the posting is still open</b>
              {link && <span className={`ja-inline ${link.alive === false ? "bad" : ""}`}>{link.detail}</span>}
            </div>
            <button className="ja-btn ghost" onClick={checkLink} disabled={!hasLink || busy === "link"}>
              {busy === "link" ? "Checking…" : "Check link"}
            </button>
          </li>

          <li className={t ? "done" : ""}>
            <div>
              <b>Tailor your resume to this job</b>
              {t && (
                <div className="ja-tailored">
                  {t.ai_note && <p className="ja-inline warn">{t.ai_note}</p>}
                  <p><span className="muted">Headline</span> {t.resume.headline}</p>
                  <p><span className="muted">Summary</span> {t.resume.summary}</p>
                  <p className="muted small">Skills and your current role's bullets are ordered by relevance to this posting. Nothing is added or reworded.</p>
                </div>
              )}
              {busy === "tailor" && <span className="ja-inline">Working. The model can take up to a minute on a CPU.</span>}
            </div>
            <span className="ja-btns">
              <button className="ja-btn" onClick={tailor} disabled={busy === "tailor"}>{t ? "Tailor again" : "Tailor resume"}</button>
              <button className="ja-btn ghost" onClick={download} disabled={busy === "pdf"}>
                {busy === "pdf" ? "Preparing…" : "Download PDF"}
              </button>
            </span>
          </li>

          <li className={cover ? "done" : ""}>
            <div>
              <b>Write a cover letter</b>
              {busy === "cover" && <span className="ja-inline">Writing. The model can take up to a minute on a CPU.</span>}
              {cover && (
                <>
                  <textarea ref={coverRef} className="ja-cover" value={cover} onChange={(e) => setCover(e.target.value)} rows={12} aria-label="Cover letter" />
                  {warnings.length > 0 && (
                    <p className="ja-inline warn">Check before sending: {warnings.join("; ")}. Edit or remove those claims.</p>
                  )}
                </>
              )}
            </div>
            <span className="ja-btns">
              <button className="ja-btn" onClick={writeCover} disabled={busy === "cover"}>{cover ? "Write again" : "Write letter"}</button>
              {cover && <button className="ja-btn ghost" onClick={copy}>{copied ? "Copied" : "Copy"}</button>}
            </span>
          </li>

          <li className={opened ? "done" : ""}>
            <div>
              <b>Open the application page</b>
              <span className="ja-inline">Do it yourself, or let the apply agent on your computer fill the form. It stops before Submit.</span>
            </div>
            {hasLink ? (
              <span className="ja-btns">
                <a className="ja-btn" href={job.url} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(true)}>Open posting</a>
                <button className="ja-btn ghost" onClick={downloadPack} disabled={busy === "pack"}>
                  {busy === "pack" ? "Preparing…" : "Apply pack"}
                </button>
              </span>
            ) : (
              <span className="muted small">No link saved for this job.</span>
            )}
          </li>

          <li className={applied ? "done" : ""}>
            <div><b>Record that you applied</b></div>
            <button className="ja-btn" onClick={() => save({ status: "applied" })} disabled={applied || busy === "save"}>
              {applied ? "Marked as applied" : "I applied"}
            </button>
          </li>
        </ol>
        <p className="muted small">Nothing is ever submitted for you. The apply agent (see apply-agent/README.md) fills the form from the Apply pack, then you review and press Submit.</p>
      </section>

      <section className="ja-block">
        <h3>Tracker</h3>
        <div className="ja-row">
          <label>Status
            <select value={job.application_status} onChange={(e) => save({ status: e.target.value })}>
              {Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
        </div>
        <textarea
          className="ja-notes" rows={3} placeholder="Notes: recruiter, referral, interview dates…" value={notes}
          onChange={(e) => setNotes(e.target.value)} aria-label="Notes"
        />
        <div className="ja-btns">
          <button className="ja-btn ghost" onClick={() => save({ notes })} disabled={notes === (job.notes || "") || busy === "save"}>Save notes</button>
          {job.source === "Manual" && <button className="ja-btn danger" onClick={remove}>Delete job</button>}
        </div>
      </section>

      <details className="ja-block">
        <summary>Full job description</summary>
        <pre className="ja-desc">{job.description || "No description."}</pre>
      </details>
    </article>
  );
}

function Chips({ items, kind, none }) {
  if (!items?.length) return <p className="muted small">{none}</p>;
  return <ul className="ja-chips">{items.map((s) => <li key={s} className={kind}>{s}</li>)}</ul>;
}

/* ------------------------------------------------------------- add a job */

function AddJob({ onCreated, guard }) {
  const [form, setForm] = useState({ title: "", company: "", url: "", description: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onCreated(await api("/jobs/manual", { method: "POST", json: form }));
    } catch (err) {
      setError(guard(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="ja-form" onSubmit={submit}>
      <h2>Add a job</h2>
      <p className="muted">Found a posting somewhere else? Paste it here to score it, tailor your resume and track it with the rest.</p>
      <label>Job title<input required minLength={2} value={form.title} onChange={set("title")} /></label>
      <label>Company<input value={form.company} onChange={set("company")} /></label>
      <label>Link to the posting (optional)<input type="url" placeholder="https://" value={form.url} onChange={set("url")} /></label>
      <label>Job description<textarea required minLength={50} rows={14} value={form.description} onChange={set("description")} placeholder="Paste the full description. At least 50 characters." /></label>
      {error && <p className="ja-err" role="alert">{error}</p>}
      <button className="ja-btn" disabled={busy}>{busy ? "Adding…" : "Add job"}</button>
    </form>
  );
}

/* ------------------------------------------------------------ my resume */

const skillsToText = (skills) => skills.map((s) => `${s.category}: ${s.items.join(", ")}`).join("\n");

function textToSkills(text) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((line) => {
    const i = line.indexOf(":");
    if (i < 1) throw new Error(`Skills line needs the form "Category: item, item": ${line}`);
    return { category: line.slice(0, i).trim(), items: line.slice(i + 1).split(",").map((x) => x.trim()).filter(Boolean) };
  });
}

function ResumeEditor({ guard, onSaved }) {
  const [p, setP] = useState(null);
  const [skillsText, setSkillsText] = useState("");
  const [rolesText, setRolesText] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback((profile) => {
    setP(profile);
    setSkillsText(skillsToText(profile.skills));
    setRolesText(profile.target_roles.join(", "));
  }, []);

  useEffect(() => {
    api("/profile").then(load).catch((e) => setError(guard(e)));
  }, [load, guard]);

  if (!p) return <p className="ja-placeholder">{error || "Loading…"}</p>;

  const field = (k) => (e) => setP((o) => ({ ...o, [k]: e.target.value }));
  const listEdit = (key, i, patch) => setP((o) => ({ ...o, [key]: o[key].map((x, n) => (n === i ? { ...x, ...patch } : x)) }));
  const lines = (s) => s.split("\n").map((l) => l.trim()).filter(Boolean);

  async function save() {
    setBusy("save"); setError(""); setMsg("");
    try {
      const body = {
        ...p,
        experience_years: Number(p.experience_years) || 0,
        skills: textToSkills(skillsText),
        target_roles: rolesText.split(",").map((x) => x.trim()).filter(Boolean),
      };
      const r = await api("/profile", { method: "PUT", json: body });
      load(r.profile);
      setMsg(`Saved. ${r.rescored} jobs re-scored against the new resume.`);
      onSaved();
    } catch (e) {
      setError(e.status ? guard(e) : e.message);
    } finally {
      setBusy("");
    }
  }

  async function reset() {
    if (!window.confirm("Replace the resume below with the original version that shipped with the app?")) return;
    try {
      load(await api("/profile/reset", { method: "POST" }));
      setMsg("Reset to the original resume.");
      onSaved();
    } catch (e) {
      setError(guard(e));
    }
  }

  async function pdf() {
    setBusy("pdf");
    try { saveBlob(await apiBlob("/profile/resume.pdf")); } catch (e) { setError(guard(e)); } finally { setBusy(""); }
  }

  return (
    <div className="ja-form wide">
      <h2>My resume</h2>
      <p className="muted">This is the base resume. For each job, the app reorders it and rewrites only the headline and summary, using these facts. Job scores use it too.</p>

      <div className="ja-grid2">
        <label>Name<input value={p.name} onChange={field("name")} /></label>
        <label>Years of experience<input type="number" min="0" max="60" step="0.5" value={p.experience_years} onChange={field("experience_years")} /></label>
      </div>
      <label>Contact line<input value={p.contact} onChange={field("contact")} /></label>
      <label>Headline<input value={p.headline} onChange={field("headline")} /></label>
      <label>Summary<textarea rows={6} value={p.summary} onChange={field("summary")} /></label>
      <label>Job titles you want (comma separated)<input value={rolesText} onChange={(e) => setRolesText(e.target.value)} /></label>
      <label>Skills, one group per line as "Category: item, item"<textarea rows={10} value={skillsText} onChange={(e) => setSkillsText(e.target.value)} /></label>

      <h3>Experience</h3>
      <p className="muted small">The first role is your current one: its bullets are reordered for each job. One bullet per line.</p>
      {p.experience.map((r, i) => (
        <fieldset key={i} className="ja-role">
          <div className="ja-grid3">
            <label>Title<input value={r.title} onChange={(e) => listEdit("experience", i, { title: e.target.value })} /></label>
            <label>Company<input value={r.company} onChange={(e) => listEdit("experience", i, { company: e.target.value })} /></label>
            <label>Dates<input value={r.dates} onChange={(e) => listEdit("experience", i, { dates: e.target.value })} /></label>
          </div>
          <label>Bullets<textarea rows={Math.max(3, r.bullets.length + 1)} value={r.bullets.join("\n")} onChange={(e) => listEdit("experience", i, { bullets: lines(e.target.value) })} /></label>
          <button type="button" className="ja-btn ghost" onClick={() => setP((o) => ({ ...o, experience: o.experience.filter((_, n) => n !== i) }))}>Remove role</button>
        </fieldset>
      ))}
      <button type="button" className="ja-btn ghost" onClick={() => setP((o) => ({ ...o, experience: [...o.experience, { title: "", company: "", dates: "", bullets: [] }] }))}>Add role</button>

      <h3>Projects</h3>
      {p.projects.map((r, i) => (
        <fieldset key={i} className="ja-role">
          <label>Project name<input value={r.name} onChange={(e) => listEdit("projects", i, { name: e.target.value })} /></label>
          <label>Bullets<textarea rows={Math.max(2, r.bullets.length + 1)} value={r.bullets.join("\n")} onChange={(e) => listEdit("projects", i, { bullets: lines(e.target.value) })} /></label>
          <button type="button" className="ja-btn ghost" onClick={() => setP((o) => ({ ...o, projects: o.projects.filter((_, n) => n !== i) }))}>Remove project</button>
        </fieldset>
      ))}
      <button type="button" className="ja-btn ghost" onClick={() => setP((o) => ({ ...o, projects: [...o.projects, { name: "", bullets: [] }] }))}>Add project</button>

      <label>Education<input value={p.education} onChange={field("education")} /></label>

      {error && <p className="ja-err" role="alert">{error}</p>}
      {msg && <p className="ja-note" role="status">{msg}</p>}
      <div className="ja-btns sticky">
        <button className="ja-btn" onClick={save} disabled={busy === "save"}>{busy === "save" ? "Saving…" : "Save resume"}</button>
        <button className="ja-btn ghost" onClick={pdf} disabled={busy === "pdf"}>Download as PDF</button>
        <button className="ja-btn ghost" onClick={reset}>Reset to original</button>
      </div>
    </div>
  );
}
