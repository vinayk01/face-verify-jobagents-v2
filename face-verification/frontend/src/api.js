const API = "/api";

export const session = {
  get token() { return sessionStorage.getItem("token"); },
  set token(v) { v ? sessionStorage.setItem("token", v) : sessionStorage.removeItem("token"); },
  get faceToken() { return sessionStorage.getItem("face_token"); },
  set faceToken(v) { v ? sessionStorage.setItem("face_token", v) : sessionStorage.removeItem("face_token"); },
  clear() { sessionStorage.clear(); },
};

function authHeaders({ faceToken, skipAuth } = {}) {
  const headers = {};
  if (skipAuth) return headers;
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  const ft = faceToken ?? session.faceToken;   // sent on every call; the server only requires it where it matters
  if (ft) headers["X-Face-Token"] = ft;
  return headers;
}

function errorFrom(res, data) {
  const d = data?.detail;
  let message = `Request failed (${res.status})`;
  if (typeof d === "string") message = d;
  else if (Array.isArray(d) && d[0]) message = `${(d[0].loc || []).slice(1).join(".")}: ${d[0].msg}`;
  const err = new Error(message);
  err.status = res.status;
  return err;
}

export async function api(path, { method = "GET", json, form, faceToken, skipAuth = false } = {}) {
  const headers = authHeaders({ faceToken, skipAuth });
  if (json) headers["Content-Type"] = "application/json";
  const res = await fetch(API + path, { method, headers, body: json ? JSON.stringify(json) : form });
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !("ok" in data)) throw errorFrom(res, data);
  return data;
}

// For file downloads (PDF). Returns { blob, filename }.
export async function apiBlob(path, { method = "GET" } = {}) {
  const res = await fetch(API + path, { method, headers: authHeaders() });
  if (!res.ok) throw errorFrom(res, await res.json().catch(() => ({})));
  const m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
  return { blob: await res.blob(), filename: m ? m[1] : "resume.pdf" };
}

export function saveBlob({ blob, filename }) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
