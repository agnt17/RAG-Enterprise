import React from "react"
import { BrowserRouter, Routes, Route, Navigate, useNavigate } from "react-router-dom"
import App from "./App"
import SettingsPage from "./SettingsPage"
import HelpPage from "./HelpPage"
import UpgradePlanPage from "./UpgradePlanPage"
import PremiumWelcomePage from "./PremiumWelcomePage"
import NotFoundPage from "./NotFoundPage"
import ServerErrorPage from "./ServerErrorPage"
import MeshBackground from "./MeshBackground"
import ErrorBoundary from "./ErrorBoundary"
import { ToastContainer } from "./Toast"
import { PageLoader } from "./Loader"
import axios, { API } from "./lib/api"

const VALID_THEMES = new Set(["light", "dark", "system"])

function getStoredThemeMode() {
  try {
    const mode = localStorage.getItem("theme") || "system"
    return VALID_THEMES.has(mode) ? mode : "system"
  } catch {
    return "system"
  }
}

function getSystemIsDark() {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches || false
}

function resolveTheme(themeMode, systemIsDark) {
  return themeMode === "system" ? (systemIsDark ? "dark" : "light") : themeMode
}

export default function AppRouter() {
  const [themeMode, setThemeMode] = React.useState(getStoredThemeMode)
  const [systemIsDark, setSystemIsDark] = React.useState(getSystemIsDark)

  React.useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)")
    if (!mq) return
    const onChange = (e) => setSystemIsDark(e.matches)
    mq.addEventListener("change", onChange)
    return () => mq.removeEventListener("change", onChange)
  }, [])

  React.useEffect(() => {
    const syncThemeMode = () => setThemeMode(getStoredThemeMode())
    const onThemeChange = () => syncThemeMode()
    const onStorage = (e) => {
      if (e.key === "theme") syncThemeMode()
    }

    window.addEventListener("docmind-theme-change", onThemeChange)
    window.addEventListener("storage", onStorage)
    return () => {
      window.removeEventListener("docmind-theme-change", onThemeChange)
      window.removeEventListener("storage", onStorage)
    }
  }, [])

  const resolvedTheme = resolveTheme(themeMode, systemIsDark)

  return (
    <>
      {/* Global base color — sits behind mesh and all page content */}
      <div
        className="fixed inset-0"
        style={{ zIndex: -2, backgroundColor: resolvedTheme === "dark" ? "#000000" : "#f0f4ff" }}
      />
      <MeshBackground resolvedTheme={resolvedTheme} />
      <BrowserRouter>
        <ErrorBoundary resolvedTheme={resolvedTheme}>
          <Routes>
            <Route path="/" element={<App />} />
            <Route
              path="/settings"
              element={
                <ProtectedRoute resolvedTheme={resolvedTheme}>
                  {({ user, token, setUser }) => (
                    <SettingsPage user={user} resolvedTheme={resolvedTheme} token={token} onUserUpdate={setUser} />
                  )}
                </ProtectedRoute>
              }
            />
            <Route path="/help" element={<HelpPage resolvedTheme={resolvedTheme} />} />
            <Route
              path="/upgrade"
              element={
                <ProtectedRoute resolvedTheme={resolvedTheme}>
                  {({ user }) => <UpgradePlanPage resolvedTheme={resolvedTheme} user={user} />}
                </ProtectedRoute>
              }
            />
            <Route
              path="/welcome"
              element={
                <ProtectedRoute resolvedTheme={resolvedTheme}>
                  {({ user }) => <PremiumWelcomePage resolvedTheme={resolvedTheme} user={user} />}
                </ProtectedRoute>
              }
            />
            <Route path="/error" element={<ServerErrorPage resolvedTheme={resolvedTheme} />} />
            <Route path="*" element={<NotFoundPage resolvedTheme={resolvedTheme} />} />
          </Routes>
        </ErrorBoundary>
      </BrowserRouter>
      <ToastContainer resolvedTheme={resolvedTheme} />
    </>
  )
}

function ProtectedRoute({ resolvedTheme, children }) {
  const navigate = useNavigate()
  const [token, setToken] = React.useState(() => localStorage.getItem("token"))
  const [user, setUser] = React.useState(null)
  const [status, setStatus] = React.useState(() => (localStorage.getItem("token") ? "loading" : "unauth"))

  React.useEffect(() => {
    const handleExpired = () => {
      setToken(null)
      setUser(null)
      setStatus("unauth")
    }
    window.addEventListener("docmind-auth-expired", handleExpired)
    return () => window.removeEventListener("docmind-auth-expired", handleExpired)
  }, [])

  React.useEffect(() => {
    if (!token) {
      setStatus("unauth")
      return
    }
    const controller = new AbortController()
    setStatus("loading")
    axios
      .get(`${API}/me`, {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
      })
      .then((res) => {
        setUser(res.data)
        setStatus("ready")
      })
      .catch((err) => {
        if (axios.isCancel(err) || err.name === "CanceledError") return
        if (err?.response?.status === 401 || err?.response?.status === 403) {
          localStorage.removeItem("token")
          setToken(null)
          setUser(null)
          setStatus("unauth")
        } else {
          setStatus("error")
        }
      })

    return () => controller.abort()
  }, [token])

  if (status === "unauth") {
    return <Navigate to="/" replace />
  }

  if (status === "loading") {
    return <PageLoader theme={resolvedTheme} message="Loading your account..." />
  }

  if (status === "error" || !user) {
    const isDark = resolvedTheme === "dark"
    return (
      <div className={`min-h-[100dvh] flex flex-col items-center justify-center px-6 text-center ${isDark ? "text-white" : "text-slate-900"}`}>
        <p className="text-lg font-semibold mb-2">Unable to load your account</p>
        <p className={`text-sm mb-6 ${isDark ? "text-slate-400" : "text-slate-600"}`}>
          Check your connection or return to the dashboard.
        </p>
        <div className="flex flex-col sm:flex-row gap-3">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="px-5 py-2.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium"
          >
            Retry
          </button>
          <button
            type="button"
            onClick={() => navigate("/")}
            className={`px-5 py-2.5 rounded-lg text-sm font-medium border ${isDark ? "border-white/15 bg-white/8 text-white" : "border-slate-300 bg-white text-slate-700"}`}
          >
            Back to Home
          </button>
        </div>
      </div>
    )
  }

  return children({ user, token, setUser })
}
