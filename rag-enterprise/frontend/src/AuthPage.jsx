import { useEffect, useState } from "react"
import { GoogleLogin } from "@react-oauth/google"
import { motion, AnimatePresence } from "framer-motion"
import axios, { API } from "./lib/api"
import { ButtonLoader } from "./Loader"
import { toast } from "./lib/toast"
import { staggerContainer, staggerItem, ease } from "./lib/animations"

export default function AuthPage({ onLogin, resolvedTheme = "dark" }) {
  const isDark = resolvedTheme === "dark"
  const [mode, setMode] = useState("login")   // "login", "register", "consent", or "verify"
  const [form, setForm] = useState({ email: "", password: "", name: "" })
  const [acceptLegal, setAcceptLegal] = useState(false)
  const [pendingGoogleConsent, setPendingGoogleConsent] = useState(null)
  const [avatarFailed, setAvatarFailed] = useState(false)
  const [verificationEmail, setVerificationEmail] = useState("")
  const [verifyCode, setVerifyCode] = useState("")
  const [info, setInfo] = useState("")
  const [resendCooldown, setResendCooldown] = useState(0)
  const [error, setError] = useState("")
  const [loading, setLoading] = useState(() => {
    const params = new URLSearchParams(window.location.search)
    return Boolean(params.get("verify_token") && params.get("email") && API)
  })

  const handle = (e) => setForm({ ...form, [e.target.name]: e.target.value })

  const parseError = (err, fallback) => {
    const detail = err?.response?.data?.detail
    if (typeof detail === "string") return detail
    if (detail?.message) return detail.message
    return fallback
  }

  const detailRetryAfter = (err) => {
    const detail = err?.response?.data?.detail
    if (typeof detail === "object" && Number.isFinite(detail?.retry_after_seconds)) {
      return Math.max(0, detail.retry_after_seconds)
    }
    return 0
  }

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const token = params.get("verify_token")
    const email = params.get("email")
    if (!token || !email || !API) return

    window.history.replaceState({}, "", window.location.pathname)
    let cancelled = false

    axios.post(`${API}/verify-email`, { email, token })
      .then((res) => {
        if (cancelled) return
        toast.success("🎉 Email verified successfully! Welcome aboard!")
        onLogin(res.data.token, res.data.user)
      })
      .catch((err) => {
        if (cancelled) return
        const detail = err?.response?.data?.detail
        const msg = typeof detail === "string"
          ? detail
          : detail?.message || "Magic link is invalid or expired. Request a new email."
        setError(msg)
        setMode("verify")
        setVerificationEmail(email)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [onLogin])

  useEffect(() => {
    if (resendCooldown <= 0) return
    const timer = setInterval(() => {
      setResendCooldown((prev) => (prev > 0 ? prev - 1 : 0))
    }, 1000)
    return () => clearInterval(timer)
  }, [resendCooldown])

  const submit = async () => {
    setLoading(true)
    setError("")
    setInfo("")

    if (mode === "register" && !acceptLegal) {
      setError("Please accept the Terms of Service, Privacy Policy, and AI Notice to continue.")
      setLoading(false)
      return
    }

    if (!API) {
      setError("API URL is not configured. Set VITE_API_URL in the frontend environment.")
      setLoading(false)
      return
    }
    try {
      const endpoint = mode === "login" ? "/login" : "/register"
      const payload = mode === "login"
        ? { email: form.email.trim().toLowerCase(), password: form.password }
        : {
          email: form.email.trim().toLowerCase(),
          password: form.password,
          name: form.name,
          accept_terms: true,
          accept_privacy: true,
        }
      const res = await axios.post(`${API}${endpoint}`, payload)
      if (res.data?.needs_verification) {
        setMode("verify")
        setVerificationEmail(res.data.email || payload.email)
        setResendCooldown(res.data.resend_after_seconds || 60)
        setInfo("We sent a verification code and a magic link to your email.")
        toast.info("📧 Verification email sent! Check your inbox.")
      } else {
        toast.success(mode === "login" ? "👋 Welcome back!" : "🎉 Account created successfully!")
        onLogin(res.data.token, res.data.user)
      }
    } catch (err) {
      const detail = err?.response?.data?.detail
      if (typeof detail === "object" && detail?.code === "EMAIL_NOT_VERIFIED") {
        setMode("verify")
        setVerificationEmail(detail.email || form.email.trim().toLowerCase())
        setInfo("Your account is pending verification. Enter OTP or use the link in your email.")
        toast.info("📧 Please verify your email to continue.")
      } else {
        setError(parseError(err, "Something went wrong"))
        toast.error(parseError(err, "Something went wrong"))
      }
    }
    setLoading(false)
  }

  const submitVerification = async () => {
    setLoading(true)
    setError("")
    setInfo("")
    if (!API) {
      setError("API URL is not configured. Set VITE_API_URL in the frontend environment.")
      setLoading(false)
      return
    }
    try {
      const res = await axios.post(`${API}/verify-email`, {
        email: verificationEmail.trim().toLowerCase(),
        otp: verifyCode.trim()
      })
      toast.success("🎉 Email verified successfully! Welcome aboard!")
      onLogin(res.data.token, res.data.user)
    } catch (err) {
      const msg = parseError(err, "Verification failed. Check your code and try again.")
      setError(msg)
      toast.error(msg)
    }
    setLoading(false)
  }

  const resendVerification = async () => {
    if (resendCooldown > 0 || !verificationEmail) return
    setLoading(true)
    setError("")
    setInfo("")
    try {
      const res = await axios.post(`${API}/resend-verification`, {
        email: verificationEmail.trim().toLowerCase()
      })
      setResendCooldown(res.data.resend_after_seconds || 60)
      setInfo("A new verification email has been sent.")
      toast.success("📧 New verification code sent!")
    } catch (err) {
      const retryAfter = detailRetryAfter(err)
      if (retryAfter > 0) setResendCooldown(retryAfter)
      setError(parseError(err, "Could not resend verification email."))
      toast.error("Could not resend email. Try again later.")
    }
    setLoading(false)
  }

  const handleGoogle = async (credentialResponse) => {
    setLoading(true)
    setError("")
    setInfo("")

    if (!API) {
      setError("API URL is not configured. Set VITE_API_URL in the frontend environment.")
      setLoading(false)
      return
    }

    if (!credentialResponse?.credential) {
      setError("Google sign-in failed. Try again.")
      toast.error("Google sign-in failed. Try again.")
      setLoading(false)
      return
    }

    try {
      const hasPreConsent = mode === "register" && acceptLegal
      // Send Google's ID token to our backend for verification
      const res = await axios.post(`${API}/auth/google`, {
        token: credentialResponse.credential,
        accept_terms: hasPreConsent,
        accept_privacy: hasPreConsent,
      })

      if (res.data?.needs_consent) {
        setPendingGoogleConsent({
          consentToken: res.data.consent_token,
          user: res.data.user || {},
        })
        setAvatarFailed(false)
        setAcceptLegal(false)
        setMode("consent")
        setLoading(false)
        return
      }

      toast.success("👋 Welcome! Signed in with Google.")
      onLogin(res.data.token, res.data.user)
    } catch (err) {
      const msg = parseError(err, "Google sign-in failed. Try again.")
      setError(msg)
      toast.error(msg)
    }
    setLoading(false)
  }

  const submitGoogleConsent = async () => {
    setError("")
    setInfo("")

    if (!acceptLegal) {
      setError("Please accept the Terms of Service, Privacy Policy, and AI Notice to continue.")
      return
    }

    if (!pendingGoogleConsent?.consentToken) {
      setMode("login")
      setAcceptLegal(false)
      setError("Your Google sign-in session expired. Please continue with Google again.")
      return
    }

    if (!API) {
      setError("API URL is not configured. Set VITE_API_URL in the frontend environment.")
      return
    }

    setLoading(true)
    try {
      const res = await axios.post(`${API}/auth/google`, {
        consent_token: pendingGoogleConsent.consentToken,
        accept_terms: true,
        accept_privacy: true,
      })
      toast.success("🎉 Welcome! Account created with Google.")
      setPendingGoogleConsent(null)
      setAcceptLegal(false)
      onLogin(res.data.token, res.data.user)
    } catch (err) {
      const msg = parseError(err, "Could not complete Google sign-up. Please try again.")
      if (err?.response?.status === 401) {
        setPendingGoogleConsent(null)
        setAcceptLegal(false)
        setMode("login")
      }
      setError(msg)
      toast.error(msg)
    }
    setLoading(false)
  }

    // ── Theme tokens ──────────────────────────────────────────
    const inputCls = isDark
      ? "w-full rounded-xl border border-slate-700/70 bg-slate-950/55 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 outline-none transition-all duration-200 focus:border-cyan-400/70 focus:bg-slate-950 focus:shadow-[0_0_0_4px_rgba(34,211,238,0.12)] sm:px-4 sm:py-3 sm:text-[15px]"
      : "w-full rounded-xl border border-slate-300 bg-white/95 px-3.5 py-2.5 text-sm text-slate-900 placeholder-slate-400 outline-none transition-all duration-200 focus:border-sky-500 focus:shadow-[0_0_0_4px_rgba(2,132,199,0.13)] sm:px-4 sm:py-3 sm:text-[15px]"

    const cardCls = isDark
      ? "auth-pane-scroll relative flex h-full flex-col overflow-y-visible rounded-3xl border border-white/12 bg-slate-950/70 p-4 backdrop-blur-2xl shadow-[0_24px_90px_rgba(2,8,23,0.68)] sm:p-6 lg:p-7"
      : "auth-pane-scroll relative flex h-full flex-col overflow-y-visible rounded-3xl border border-slate-200/90 bg-white/90 p-4 backdrop-blur-2xl shadow-[0_24px_90px_rgba(15,23,42,0.18)] sm:p-6 lg:p-7"

    const paneHeightCls = "h-auto"

    const titleCls = isDark ? "text-3xl font-semibold leading-tight text-white sm:text-[34px]" : "text-3xl font-semibold leading-tight text-slate-900 sm:text-[34px]"
    const subtitleCls = isDark ? "mt-1 text-sm text-slate-400" : "mt-1 text-sm text-slate-500"
    const fieldLabelCls = isDark ? "mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-400" : "mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-500"
    const dividerLine = isDark ? "h-px flex-1 bg-white/12" : "h-px flex-1 bg-slate-200"
    const dividerText = isDark ? "text-xs text-slate-500" : "text-xs text-slate-400"
    const footerText = isDark ? "text-center text-xs text-slate-500" : "text-center text-xs text-slate-500"
    const footerLink = isDark ? "font-medium text-cyan-300 hover:text-cyan-200 transition-colors duration-150" : "font-medium text-sky-600 hover:text-sky-700 transition-colors duration-150"
    const resendBtn = isDark ? "w-full rounded-xl border border-white/15 py-2.5 text-sm text-slate-200 transition-colors duration-150 hover:bg-white/5 disabled:cursor-not-allowed disabled:opacity-40" : "w-full rounded-xl border border-slate-200 py-2.5 text-sm text-slate-700 transition-colors duration-150 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
    const verifyNote = isDark ? "text-xs text-slate-400" : "text-xs text-slate-500"
    const verifyEmail = isDark ? "font-medium text-slate-200" : "font-medium text-slate-800"
    const legalNote = isDark ? "text-xs text-slate-400" : "text-xs text-slate-500"

    const modeTabsWrap = isDark ? "grid grid-cols-2 gap-1 rounded-xl bg-white/5 p-1" : "grid grid-cols-2 gap-1 rounded-xl bg-slate-100 p-1"
    const modeTabBase = "rounded-lg px-2.5 py-2 text-xs font-semibold transition-colors duration-150 sm:px-3 sm:text-sm"
    const modeTabActive = isDark ? "bg-cyan-400 text-slate-950" : "bg-sky-600 text-white"
    const modeTabIdle = isDark ? "text-slate-300 hover:bg-white/8" : "text-slate-600 hover:bg-white"
    const googleWrapCls = isDark ? "flex w-full justify-center rounded-xl border border-white/12 bg-white/5 p-2 sm:p-3" : "flex w-full justify-center rounded-xl border border-slate-200 bg-slate-50 p-2 sm:p-3"
    const infoBoxCls = isDark ? "rounded-lg border border-cyan-500/20 bg-cyan-500/10 px-3 py-2 text-xs text-cyan-200" : "rounded-lg border border-cyan-200 bg-cyan-50 px-3 py-2 text-xs text-cyan-700"
    const errorBoxCls = isDark ? "rounded-lg border border-red-500/25 bg-red-500/12 px-3 py-2 text-xs text-red-200" : "rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700"
    const consentUser = pendingGoogleConsent?.user
    const consentInitial = (consentUser?.name?.[0] || consentUser?.email?.[0] || "G").toUpperCase()
    const isAuthTabMode = mode === "login" || mode === "register"

    const renderLegalConsentCheckbox = () => (
      <motion.label
        variants={staggerItem}
        className={`${legalNote} flex cursor-pointer items-start gap-2.5 rounded-xl border px-3 py-2.5 ${isDark ? "border-white/10 bg-white/5" : "border-slate-200 bg-slate-50"}`}
      >
        <input
          type="checkbox"
          checked={acceptLegal}
          onChange={(e) => {
            setAcceptLegal(e.target.checked)
            if (e.target.checked) setError("")
          }}
          className="mt-0.5"
        />
        <span>
          I agree to the{" "}
          <a href="/legal/terms-of-service.html" target="_blank" rel="noreferrer" className={footerLink}>
            Terms of Service
          </a>,{" "}
          <a href="/legal/privacy-policy.html" target="_blank" rel="noreferrer" className={footerLink}>
            Privacy Policy
          </a>{" "}and{" "}
          <a href="/legal/ai-transparency.html" target="_blank" rel="noreferrer" className={footerLink}>
            AI Notice
          </a>
          .
        </span>
      </motion.label>
    )

    const quickNotes = [
      "Hybrid retrieval combines vector search with BM25 for better relevance.",
      "Chunk-level citations let you verify the exact supporting source text.",
      "Per-user namespaces keep document indexes isolated across accounts.",
      "Cross-encoder reranking improves precision before final context selection.",
      "Upload processing tracks indexing state so query readiness is explicit.",
    ]

    const trustNotes = [
      { value: "Vector + BM25", label: "Hybrid retrieval" },
      { value: "Cited", label: "Traceable answers" },
      { value: "Per-user", label: "Data isolation" },
    ]

    return (
      <div className="relative min-h-[100dvh] overflow-x-clip px-3 py-4 sm:px-5 sm:py-6 lg:px-6 lg:py-6">
        <div
          className={`pointer-events-none absolute inset-0 ${isDark
              ? "bg-[radial-gradient(circle_at_15%_18%,rgba(6,182,212,0.16),transparent_34%),radial-gradient(circle_at_86%_12%,rgba(59,130,246,0.14),transparent_36%),radial-gradient(circle_at_72%_84%,rgba(20,184,166,0.12),transparent_40%)]"
              : "bg-[radial-gradient(circle_at_15%_18%,rgba(14,165,233,0.18),transparent_34%),radial-gradient(circle_at_86%_12%,rgba(56,189,248,0.16),transparent_36%),radial-gradient(circle_at_72%_84%,rgba(45,212,191,0.12),transparent_40%)]"
            }`}
        />
        <div
          className={`pointer-events-none absolute inset-0 opacity-40 ${isDark
              ? "[background-image:linear-gradient(rgba(148,163,184,0.06)_1px,transparent_1px),linear-gradient(90deg,rgba(148,163,184,0.06)_1px,transparent_1px)] [background-size:52px_52px]"
              : "[background-image:linear-gradient(rgba(15,23,42,0.04)_1px,transparent_1px),linear-gradient(90deg,rgba(15,23,42,0.04)_1px,transparent_1px)] [background-size:52px_52px]"
            }`}
        />

        <motion.div
          variants={staggerContainer}
          initial="initial"
          animate="animate"
          className="relative mx-auto grid min-h-[100dvh] w-full max-w-6xl content-center items-stretch gap-4 md:gap-5 lg:grid-cols-[1.08fr_0.92fr]"
        >
          <motion.aside
            variants={staggerItem}
            className={`${paneHeightCls} relative hidden flex-col overflow-hidden rounded-[30px] border p-4 sm:p-6 lg:flex lg:p-8 ${isDark
                ? "border-white/12 bg-white/[0.03] shadow-[0_24px_80px_rgba(2,8,23,0.56)]"
                : "border-slate-200/80 bg-white/75 shadow-[0_24px_80px_rgba(15,23,42,0.14)]"
              }`}
          >
            <div className="relative z-10 flex h-full flex-col">
              <p className={isDark ? "text-xs font-semibold uppercase tracking-[0.18em] text-cyan-300/80" : "text-xs font-semibold uppercase tracking-[0.18em] text-sky-700/80"}>
                DocMind AI
              </p>
              <h2 className={isDark ? "mt-3 text-[30px] font-semibold leading-[1.08] text-white sm:mt-4 sm:text-4xl 2xl:text-[42px]" : "mt-3 text-[30px] font-semibold leading-[1.08] text-slate-900 sm:mt-4 sm:text-4xl 2xl:text-[42px]"}>
                Document Intelligence
              </h2>
              <p className={isDark ? "mt-4 max-w-md text-sm leading-relaxed text-slate-300" : "mt-4 max-w-md text-sm leading-relaxed text-slate-600"}>
                Upload, index, and query documents with verifiable output.
              </p>

              <div className="mt-6 space-y-2.5 sm:mt-8 sm:space-y-3">
                {quickNotes.map((item, idx) => (
                  <motion.div
                    key={item}
                    variants={staggerItem}
                    className={isDark ? "flex items-center gap-2.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2.5 text-sm text-slate-200 sm:gap-3 sm:px-4 sm:py-3" : "flex items-center gap-2.5 rounded-xl border border-slate-200 bg-white/85 px-3 py-2.5 text-sm text-slate-700 sm:gap-3 sm:px-4 sm:py-3"}
                  >
                    <span className={isDark ? "inline-flex h-6 w-6 items-center justify-center rounded-full bg-cyan-400/20 text-xs font-semibold text-cyan-200" : "inline-flex h-6 w-6 items-center justify-center rounded-full bg-sky-100 text-xs font-semibold text-sky-700"}>
                      {idx + 1}
                    </span>
                    <span>{item}</span>
                  </motion.div>
                ))}
              </div>

              <div className="mt-auto grid grid-cols-3 gap-2 pt-6 sm:gap-3 sm:pt-8">
                {trustNotes.map((item) => (
                  <div
                    key={item.label}
                    className={isDark ? "rounded-xl border border-white/10 bg-white/5 px-3 py-3" : "rounded-xl border border-slate-200 bg-white/90 px-3 py-3"}
                  >
                    <p className={isDark ? "text-sm font-semibold text-white" : "text-sm font-semibold text-slate-900"}>{item.value}</p>
                    <p className={isDark ? "mt-1 text-[10px] uppercase tracking-wide text-slate-400" : "mt-1 text-[10px] uppercase tracking-wide text-slate-500"}>{item.label}</p>
                  </div>
                ))}
              </div>
            </div>
          </motion.aside>

          <motion.section variants={staggerItem} className={`${paneHeightCls} relative mx-auto w-full max-w-xl lg:max-w-none`}>
            <div className={isDark ? "pointer-events-none absolute -inset-3 rounded-[34px] bg-cyan-500/12 blur-xl" : "pointer-events-none absolute -inset-3 rounded-[34px] bg-sky-300/35 blur-xl"} />

            <motion.div variants={staggerItem} className={cardCls}>
              <div
                className={`pointer-events-none absolute inset-x-0 top-0 h-px ${isDark ? "bg-linear-to-r from-transparent via-cyan-300/70 to-transparent" : "bg-linear-to-r from-transparent via-sky-500/70 to-transparent"
                  }`}
              />

              <div className="mb-4 flex items-start justify-between gap-3 sm:gap-4">
                <div>
                  <h1 className={titleCls}>DocMind AI</h1>
                  <AnimatePresence mode="wait">
                    <motion.p
                      key={mode}
                      initial={{ opacity: 0, y: 4 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0, y: -4 }}
                      transition={{ duration: 0.2 }}
                      className={subtitleCls}
                    >
                      {mode === "login"
                        ? "Sign in to your account"
                        : mode === "register"
                          ? "Create a new account"
                          : mode === "consent"
                            ? "Review and accept policies"
                            : "Verify your email"}
                    </motion.p>
                  </AnimatePresence>
                </div>
              </div>

              {isAuthTabMode && (
                <>
                  <div className={`${modeTabsWrap} mb-4`}>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setMode("login")
                        setError("")
                        setInfo("")
                        setPendingGoogleConsent(null)
                        setAcceptLegal(false)
                      }}
                      className={`${modeTabBase} ${mode === "login" ? modeTabActive : modeTabIdle} disabled:opacity-60`}
                    >
                      Sign in
                    </button>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setMode("register")
                        setError("")
                        setInfo("")
                        setPendingGoogleConsent(null)
                        setAcceptLegal(false)
                      }}
                      className={`${modeTabBase} ${mode === "register" ? modeTabActive : modeTabIdle} disabled:opacity-60`}
                    >
                      Create account
                    </button>
                  </div>

                  <div className={googleWrapCls}>
                    <GoogleLogin
                      onSuccess={handleGoogle}
                      onError={() => setError("Google sign-in failed")}
                      useOneTap={false}
                      theme={isDark ? "filled_black" : "outline"}
                      shape="pill"
                      text="continue_with"
                    />
                  </div>

                  <div className="my-4 flex items-center gap-2.5 sm:gap-3">
                    <div className={dividerLine} />
                    <span className={`${dividerText} shrink-0`}>or continue with email</span>
                    <div className={dividerLine} />
                  </div>
                </>
              )}

              <AnimatePresence mode="wait">
                {isAuthTabMode ? (
                  <motion.form
                    key="auth"
                    variants={staggerContainer}
                    initial="initial"
                    animate="animate"
                    exit={{ opacity: 0, y: -6 }}
                    onSubmit={(e) => { e.preventDefault(); submit() }}
                    className="flex flex-col gap-3"
                  >
                    {mode === "register" && (
                      <motion.div variants={staggerItem}>
                        <label htmlFor="auth-name" className={fieldLabelCls}>Full name</label>
                        <input
                          id="auth-name"
                          name="name"
                          placeholder="Enter your name"
                          value={form.name}
                          onChange={handle}
                          autoComplete="name"
                          className={inputCls}
                        />
                      </motion.div>
                    )}

                    <motion.div variants={staggerItem}>
                      <label htmlFor="auth-email" className={fieldLabelCls}>Email address</label>
                      <input
                        id="auth-email"
                        name="email"
                        type="email"
                        placeholder="you@gmail.com"
                        value={form.email}
                        onChange={handle}
                        required
                        autoComplete="email"
                        className={inputCls}
                      />
                    </motion.div>

                    <motion.div variants={staggerItem}>
                      <label htmlFor="auth-password" className={fieldLabelCls}>Password</label>
                      <input
                        id="auth-password"
                        name="password"
                        type="password"
                        placeholder="Enter your password"
                        value={form.password}
                        onChange={handle}
                        required
                        autoComplete={mode === "login" ? "current-password" : "new-password"}
                        className={inputCls}
                      />
                    </motion.div>

                    {mode === "register" && renderLegalConsentCheckbox()}

                    <AnimatePresence>
                      {info && (
                        <motion.p
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className={infoBoxCls}
                        >
                          {info}
                        </motion.p>
                      )}
                      {error && (
                        <motion.p
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className={errorBoxCls}
                        >
                          {error}
                        </motion.p>
                      )}
                    </AnimatePresence>

                    <motion.button
                      variants={staggerItem}
                      type="submit"
                      disabled={loading}
                      whileHover={!loading ? { scale: 1.01, boxShadow: "0 10px 28px rgba(56,189,248,0.25)" } : {}}
                      whileTap={!loading ? { scale: 0.98 } : {}}
                      transition={ease.spring}
                      className="mt-1 flex w-full items-center justify-center rounded-xl bg-linear-to-r from-sky-400 to-cyan-300 py-2.5 text-sm font-semibold text-slate-950 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {loading ? <ButtonLoader text="Please wait..." /> : mode === "login" ? "Sign in" : "Create account"}
                    </motion.button>
                  </motion.form>
                ) : mode === "consent" ? (
                  <motion.form
                    key="consent"
                    variants={staggerContainer}
                    initial="initial"
                    animate="animate"
                    exit={{ opacity: 0, y: -6 }}
                    onSubmit={(e) => { e.preventDefault(); submitGoogleConsent() }}
                    className="flex flex-col gap-3.5"
                  >
                    <motion.div
                      variants={staggerItem}
                      className={`flex items-center gap-3 rounded-2xl border p-3 ${isDark ? "border-white/12 bg-white/5" : "border-slate-200 bg-slate-50"}`}
                    >
                      {consentUser?.picture && !avatarFailed ? (
                        <img
                          src={consentUser.picture}
                          alt={consentUser.name || consentUser.email || "Google profile"}
                          referrerPolicy="no-referrer"
                          onError={() => setAvatarFailed(true)}
                          className="h-10 w-10 shrink-0 rounded-full object-cover"
                        />
                      ) : (
                        <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-sm font-semibold ${isDark ? "bg-cyan-400/20 text-cyan-200" : "bg-sky-100 text-sky-700"}`}>
                          {consentInitial}
                        </div>
                      )}
                      <div className="min-w-0">
                        <p className={`truncate text-sm font-semibold ${isDark ? "text-slate-100" : "text-slate-900"}`}>
                          {consentUser?.name || "Google Account"}
                        </p>
                        <p className={`truncate text-xs ${isDark ? "text-slate-400" : "text-slate-500"}`}>
                          {consentUser?.email}
                        </p>
                      </div>
                    </motion.div>

                    <motion.p variants={staggerItem} className={verifyNote}>
                      One last step before creating your DocMind AI account. Please accept our Terms, Privacy Policy, and AI Notice to continue.
                    </motion.p>

                    {renderLegalConsentCheckbox()}

                    <AnimatePresence>
                      {error && (
                        <motion.p
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className={errorBoxCls}
                        >
                          {error}
                        </motion.p>
                      )}
                    </AnimatePresence>

                    <motion.button
                      variants={staggerItem}
                      type="submit"
                      disabled={loading}
                      whileHover={!loading ? { scale: 1.01, boxShadow: "0 10px 28px rgba(56,189,248,0.25)" } : {}}
                      whileTap={!loading ? { scale: 0.98 } : {}}
                      transition={ease.spring}
                      className="mt-1 flex w-full items-center justify-center rounded-xl bg-linear-to-r from-sky-400 to-cyan-300 py-2.5 text-sm font-semibold text-slate-950 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {loading ? <ButtonLoader text="Creating account..." /> : "Accept & Continue"}
                    </motion.button>
                  </motion.form>
                ) : (
                  <motion.form
                    key="verify"
                    variants={staggerContainer}
                    initial="initial"
                    animate="animate"
                    exit={{ opacity: 0, y: -6 }}
                    onSubmit={(e) => { e.preventDefault(); submitVerification() }}
                    className="flex flex-col gap-3"
                  >
                    <motion.p variants={staggerItem} className={verifyNote}>
                      Code sent to <span className={verifyEmail}>{verificationEmail}</span>
                    </motion.p>

                    <motion.div variants={staggerItem}>
                      <label htmlFor="auth-otp" className={fieldLabelCls}>Verification code</label>
                      <input
                        id="auth-otp"
                        name="otp"
                        inputMode="numeric"
                        maxLength={6}
                        autoComplete="one-time-code"
                        placeholder="Enter 6-digit code"
                        value={verifyCode}
                        onChange={(e) => setVerifyCode(e.target.value.replace(/\D/g, ""))}
                        required
                        className={inputCls}
                      />
                    </motion.div>

                    <AnimatePresence>
                      {info && (
                        <motion.p
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className={infoBoxCls}
                        >
                          {info}
                        </motion.p>
                      )}
                      {error && (
                        <motion.p
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className={errorBoxCls}
                        >
                          {error}
                        </motion.p>
                      )}
                    </AnimatePresence>

                    <motion.button
                      variants={staggerItem}
                      type="submit"
                      disabled={loading}
                      whileHover={!loading ? { scale: 1.01 } : {}}
                      whileTap={!loading ? { scale: 0.98 } : {}}
                      transition={ease.spring}
                      className="flex w-full items-center justify-center rounded-xl bg-linear-to-r from-sky-400 to-cyan-300 py-2.5 text-sm font-semibold text-slate-950 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {loading ? <ButtonLoader text="Please wait..." /> : "Verify and continue"}
                    </motion.button>

                    <motion.button
                      variants={staggerItem}
                      type="button"
                      onClick={resendVerification}
                      disabled={loading || resendCooldown > 0}
                      whileHover={resendCooldown === 0 && !loading ? { scale: 1.01 } : {}}
                      whileTap={resendCooldown === 0 && !loading ? { scale: 0.99 } : {}}
                      transition={ease.spring}
                      className={resendBtn}
                    >
                      {resendCooldown > 0 ? `Resend in ${resendCooldown}s` : "Resend verification email"}
                    </motion.button>
                  </motion.form>
                )}
              </AnimatePresence>

              <p className={`${footerText} mt-4`}>
                {isAuthTabMode ? (
                  <>
                    {mode === "login" ? "Need an account? " : "Already have an account? "}
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setMode(mode === "login" ? "register" : "login")
                        setError("")
                        setInfo("")
                        setPendingGoogleConsent(null)
                        setAcceptLegal(false)
                      }}
                      className={`${footerLink} disabled:opacity-40`}
                    >
                      {mode === "login" ? "Create one" : "Sign in"}
                    </button>
                  </>
                ) : mode === "consent" ? (
                  <>
                    Not your account?{" "}
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        setMode("login")
                        setPendingGoogleConsent(null)
                        setAcceptLegal(false)
                        setError("")
                        setInfo("")
                      }}
                      className={`${footerLink} disabled:opacity-40`}
                    >
                      Use a different account
                    </button>
                  </>
                ) : (
                  <>
                    Wrong email?{" "}
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => { setMode("login"); setVerifyCode(""); setError(""); setInfo("") }}
                      className={`${footerLink} disabled:opacity-40`}
                    >
                      Back to sign in
                    </button>
                  </>
                )}
              </p>
            </motion.div>
          </motion.section>
        </motion.div>
      </div>
    )
  }