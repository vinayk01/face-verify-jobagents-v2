import { Navigate, Route, Routes } from "react-router-dom";
import { session } from "./api";
import Login from "./pages/Login.jsx";
import FaceScan from "./pages/FaceScan.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Jobs from "./pages/Jobs.jsx";

// Step 1 must be done (logged in) to see /scan
function RequireLogin({ children }) {
  return session.token ? children : <Navigate to="/" replace />;
}

// Step 2 must be done (face verified) to see /dashboard
function RequireFace({ children }) {
  if (!session.token) return <Navigate to="/" replace />;
  return session.faceToken ? children : <Navigate to="/scan" replace />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Login />} />
      <Route path="/scan" element={<RequireLogin><FaceScan /></RequireLogin>} />
      <Route path="/dashboard" element={<RequireFace><Dashboard /></RequireFace>} />
      <Route path="/jobs" element={<RequireFace><Jobs /></RequireFace>} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
