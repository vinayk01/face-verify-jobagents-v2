import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, session } from "../api";

const REASONS = {
  no_face: "No face found. Move into the frame.",
  multiple_faces: "Only one person should be in the frame.",
  face_too_small: "Move closer to the camera.",
  blurry: "Image is blurry. Hold still and try again.",
  bad_lighting: "Lighting is too dark or too bright.",
  low_confidence: "Face not clear enough. Face the camera.",
  first_frame_not_frontal: "Look straight at the camera for the first photo.",
  liveness_failed: "Head turn not detected. Turn further and try again.",
  frames_identity_mismatch: "The two photos did not match each other.",
  no_match: "Face does not match this account.",
  not_enrolled: "No face enrolled yet.",
  locked_out: "Too many attempts. Wait a few minutes.",
};

export default function FaceScan() {
  const nav = useNavigate();
  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const [enrolled, setEnrolled] = useState(null); // null = loading
  const [consent, setConsent] = useState(false);
  const [step, setStep] = useState("idle");       // idle | straight | turn
  const [ch, setCh] = useState(null);             // {mode, challenge, action, neutral}
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  useEffect(() => {
    api("/me").then((m) => setEnrolled(m.enrolled)).catch(() => { session.clear(); nav("/"); });
    return stopCamera;
  }, []);

  function stopCamera() {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
  }

  async function start() {
    setMsg(null);
    const mode = enrolled ? "verify" : "enroll";
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: 640, height: 480 } });
      streamRef.current = stream;
      videoRef.current.srcObject = stream;
      await videoRef.current.play();
      const c = await api(`/face/challenge?mode=${mode}`, { method: "POST" });
      setCh({ mode, challenge: c.challenge, action: c.action });
      setStep("straight");
    } catch (e) {
      stopCamera();
      setMsg({ text: e.name === "NotAllowedError" ? "Camera blocked. Allow camera access in the browser." : e.message });
    }
  }

  // raw (unmirrored) frame; only the on-screen preview is mirrored
  function snap() {
    const v = videoRef.current;
    const c = document.createElement("canvas");
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext("2d").drawImage(v, 0, 0);
    return new Promise((r) => c.toBlob(r, "image/jpeg", 0.92));
  }

  async function capture() {
    const blob = await snap();
    if (step === "straight") { setCh({ ...ch, neutral: blob }); setStep("turn"); return; }

    setBusy(true);
    const form = new FormData();
    form.append("challenge", ch.challenge);
    form.append("neutral", ch.neutral, "neutral.jpg");
    form.append("turned", blob, "turned.jpg");
    if (ch.mode === "enroll") form.append("consent", "true");
    try {
      const r = await api(`/face/${ch.mode}`, { method: "POST", form });
      if (!r.ok) {
        setMsg({ text: REASONS[r.reason] || r.reason });
      } else if (ch.mode === "enroll") {
        setEnrolled(true);
        setMsg({ text: "Face saved. Now scan again to log in.", ok: true });
      } else {
        session.faceToken = r.verified_token;   // proof that the face matched
        nav("/dashboard");                       // <-- NEXT PAGE
      }
    } catch (e) {
      setMsg({ text: e.message });
    } finally {
      setBusy(false); setStep("idle"); stopCamera();
    }
  }

  async function deleteFace() {
    try {
      await api("/face", { method: "DELETE" });
      setEnrolled(false); setMsg({ text: "Face data deleted.", ok: true });
    } catch (e) {
      setMsg({ text: e.message === "face_verification_required"
        ? "Scan your face first, then you can delete or replace it. Locked out? Run the reset-face command on the server (see README)."
        : e.message });
    }
  }

  const prompt = step === "straight"
    ? "Look straight at the camera, then press Capture."
    : `Turn your head toward your ${ch?.action} shoulder, then press Capture.`;

  if (enrolled === null) return <main><p>Loading…</p></main>;

  return (
    <main>
      <h1>{enrolled ? "Scan your face" : "Set up face login"}</h1>
      <div className="card">
        <video ref={videoRef} playsInline muted style={{ display: step === "idle" ? "none" : "block" }} />
        {step !== "idle" ? (
          <>
            <p>{prompt}</p>
            <button onClick={capture} disabled={busy}>{busy ? "Checking…" : "Capture"}</button>
            <button className="ghost" onClick={() => { setStep("idle"); stopCamera(); }}>Cancel</button>
          </>
        ) : (
          <>
            {!enrolled && (
              <label className="consent">
                <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                <span>I agree to store an encrypted face template to verify my identity. I can delete it any time.</span>
              </label>
            )}
            <button onClick={start} disabled={!enrolled && !consent}>
              {enrolled ? "Start face scan" : "Enroll my face"}
            </button>
            {enrolled && <button className="ghost" onClick={deleteFace}>Delete face data</button>}
          </>
        )}
        {msg && <p className={`msg ${msg.ok ? "ok" : "bad"}`}>{msg.text}</p>}
      </div>
      <button className="ghost" onClick={() => { session.clear(); nav("/"); }}>Log out</button>
    </main>
  );
}
