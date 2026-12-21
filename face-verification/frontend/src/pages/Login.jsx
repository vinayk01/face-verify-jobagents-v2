import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, session } from "../api";

export default function Login() {
  const nav = useNavigate();
  const videoRef = useRef(null);
  const streamRef = useRef(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [faceEmail, setFaceEmail] = useState("");
  const [err, setErr] = useState("");
  const [faceErr, setFaceErr] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [cameraOn, setCameraOn] = useState(false);
  const [faceLoading, setFaceLoading] = useState(false);

  function stopCamera() {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) videoRef.current.srcObject = null;
    setCameraOn(false);
  }

  useEffect(() => {
    startCamera();

    return () => {
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
      }
    };
  }, []);

  // Scan automatically while the camera is active and an email is entered.
  useEffect(() => {
    if (!cameraOn || !faceEmail.trim()) return;

    let busy = false;

    const scan = async () => {
      if (busy) return;
      busy = true;
      try {
        await faceLogin();
      } finally {
        busy = false;
      }
    };

    scan();
    const timer = setInterval(scan, 2500);

    return () => clearInterval(timer);
  }, [cameraOn, faceEmail]);

  async function startCamera() {
    setFaceErr("");

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("Camera access is not supported. Use HTTPS or localhost.");
      }

      stopCamera();

      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: "user",
          width: { ideal: 640 },
          height: { ideal: 480 },
        },
        audio: false,
      });

      streamRef.current = stream;

      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }

      setCameraOn(true);
    } catch (error) {
      setFaceErr(error.message || "Unable to access the camera. Check browser permissions.");
    }
  }

  function getFaceError(reason) {
    const messages = {
      no_face: "No face detected. Look directly at the camera.",
      multiple_faces: "More than one face detected. Keep only your face in the frame.",
      face_too_small: "Move closer to the camera.",
      blurry: "Your image is blurry. Hold still and try again.",
      bad_lighting: "Lighting is insufficient. Move to a well-lit place.",
      low_confidence: "Face detection was unclear. Adjust your position and try again.",
      face_not_frontal: "Look straight at the camera. Side-facing images are not accepted.",
      face_login_failed: "Face verification failed. Check your email or try password login.",
      locked_out: "Too many failed attempts. Please try again later.",
      image_too_large: "Image is too large. Please try again.",
      bad_image: "Could not read the camera image. Please try again.",
    };

    return messages[reason] || "Face verification failed. Please try again.";
  }

  async function faceLogin() {
    setFaceErr("");

    if (!faceEmail.trim()) {
      setFaceErr("Enter your registered email address.");
      return;
    }

    const video = videoRef.current;

    if (!streamRef.current || !video || video.readyState < 2 ||
        !video.videoWidth || !video.videoHeight) {
      setFaceErr("Start the camera and wait for the preview.");
      return;
    }

    setFaceLoading(true);

    try {
      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;

      const context = canvas.getContext("2d");
      context.drawImage(video, 0, 0, canvas.width, canvas.height);

      const blob = await new Promise((resolve) =>
        canvas.toBlob(resolve, "image/jpeg", 0.9)
      );

      if (!blob) {
        throw new Error("Could not capture the camera image.");
      }

      const form = new FormData();
      form.append("email", faceEmail.trim());
      form.append("image", blob, "face-login.jpg");

      const result = await api("/auth/face/login", {
        method: "POST",
        form,
        skipAuth: true,
      });

      if (!result.ok) {
        const temporaryReasons = [
          "no_face", "no_suitable_face", "face_too_small",
          "blurry", "bad_lighting", "low_confidence",
          "face_not_frontal", "face_login_failed", "scan_too_soon"
        ];

        if (!temporaryReasons.includes(result.reason)) {
          setFaceErr(getFaceError(result.reason));
        }
        return;
      }

      session.clear();
      session.token = result.token;
      session.faceToken = result.verified_token;

      stopCamera();
      nav("/dashboard");
    } catch (error) {
      setFaceErr(error.message || "Face login failed. Please try again.");
    } finally {
      setFaceLoading(false);
    }
  }

  async function submit(kind) {
    setErr("");

    if (!email.trim() || !password) {
      setErr("Please enter your email and password.");
      return;
    }

    setLoading(true);

    try {
      if (kind === "register") {
        await api("/auth/register", {
          method: "POST",
          json: { email, password },
        });
      }

      const result = await api("/auth/login", {
        method: "POST",
        json: { email, password },
      });

      session.clear();
      session.token = result.token;
      nav("/scan");
    } catch (error) {
      setErr(error.message || "Authentication failed. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="login-page">
      <section className="login-hero">
        <div className="hero-content">
          <div className="brand">
            <div className="brand-icon">
              <svg viewBox="0 0 40 40" fill="none" aria-hidden="true">
                <path
                  d="M13 5H8a3 3 0 0 0-3 3v5m22-8h5a3 3 0 0 1 3 3v5M5 27v5a3 3 0 0 0 3 3h5m22-8v5a3 3 0 0 1-3 3h-5"
                  stroke="currentColor" strokeWidth="3" strokeLinecap="round"
                />
                <circle cx="20" cy="17" r="6" stroke="currentColor" strokeWidth="2.5" />
                <path d="M11 31c1.5-5 5-7 9-7s7.5 2 9 7" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
              </svg>
            </div>
            <div>
              <div className="brand-name">FaceGuard AI</div>
              <div className="brand-subtitle">Intelligent Face Verification</div>
            </div>
          </div>

          <div className="face-login-content">
            <h1>Face Login</h1>
            <p className="face-login-description">
              Verify your identity with one clear, frontal face image.
              No head-turn steps are required during login.
            </p>

            <label className="face-login-label" htmlFor="face-email">
              Registered email address
            </label>
            <input
              id="face-email"
              className="face-email-input"
              type="email"
              placeholder="Enter your registered email"
              value={faceEmail}
              onChange={(event) => setFaceEmail(event.target.value)}
              autoComplete="email"
            />

            <div className="camera-box">
              <video
                ref={videoRef}
                className="face-camera"
                autoPlay
                muted
                playsInline
              />
              {!cameraOn && (
                <div className="camera-placeholder">
                  <span className="camera-symbol">◎</span>
                  <strong>Camera preview</strong>
                  <span>Requesting camera access...</span>
                </div>
              )}
              {cameraOn && (
                <div className="camera-status">
                  <span /> Camera active
                </div>
              )}
            </div>

            <p className="camera-instructions">
              Enter your registered email and look straight at the camera.
              Face verification runs automatically every few seconds.
            </p>

            {faceErr && (
              <p className="face-login-error" role="alert">{faceErr}</p>
            )}

            <p className="camera-instructions">
              {cameraOn
                ? (faceEmail.trim()
                    ? "Camera active — scanning for your registered face..."
                    : "Camera active — enter your registered email to begin scanning.")
                : "Allow camera access in your browser to start face login."}
            </p>

            <p className="face-login-footnote">
              Login completes automatically when your registered face is
              matched. You can also use password login on the right.
            </p>
          </div>
        </div>
      </section>

      <section className="login-panel">
        <div className="login-form-wrap">
          <div className="mobile-brand">FaceGuard AI</div>

          <h2>Welcome back</h2>
          <p className="login-intro">Sign in with your email and password</p>

          <form
            className="auth-form"
            onSubmit={(event) => {
              event.preventDefault();
              submit("login");
            }}
          >
            <label htmlFor="email">Email address</label>
            <div className="input-wrap">
              <span className="input-icon" aria-hidden="true">✉</span>
              <input
                id="email"
                type="email"
                placeholder="Enter your email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                autoComplete="email"
                required
              />
            </div>

            <div className="password-label-row">
              <label htmlFor="password">Password</label>
            </div>
            <div className="input-wrap">
              <span className="input-icon" aria-hidden="true">▣</span>
              <input
                id="password"
                type={showPassword ? "text" : "password"}
                placeholder="Enter your password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete="current-password"
                required
              />
              <button
                type="button"
                className="password-toggle"
                onClick={() => setShowPassword(!showPassword)}
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>

            <label className="remember-row">
              <input type="checkbox" />
              Remember me
            </label>

            {err && <p className="login-error" role="alert">{err}</p>}

            <button className="signin-button" type="submit" disabled={loading}>
              {loading ? "Please wait..." : "Sign in"}
            </button>
          </form>

          <div className="form-divider">
            <span />
            <small>New to FaceGuard AI?</small>
            <span />
          </div>

          <button
            className="create-account-button"
            type="button"
            disabled={loading}
            onClick={() => submit("register")}
          >
            Create an account
          </button>

          <div className="security-note">
            <span className="security-icon">♧</span>
            <p>
              New users complete face enrollment, consent, and liveness
              verification after creating their account.
            </p>
          </div>

          <div className="login-footer">
            © {new Date().getFullYear()} FaceGuard AI. All rights reserved.
          </div>
        </div>
      </section>
    </main>
  );
}
