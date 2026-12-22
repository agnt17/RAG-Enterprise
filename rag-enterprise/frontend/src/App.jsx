import { useState, useEffect, useCallback, useRef } from "react"
import { motion, AnimatePresence } from "framer-motion"
import { FileText } from "lucide-react"
import AuthPage from "./AuthPage"
import { toast } from "./lib/toast"

import axios, { API } from "./lib/api"
import { themes } from "./lib/themes"
import { getTime, formatTimestamp } from "./lib/utils"
import Sidebar from "./components/Sidebar"
import ChatHeader from "./components/ChatHeader"
import ChatMessages from "./components/ChatMessages"
import QuickActions from "./components/QuickActions"
import ChatInput from "./components/ChatInput"
import SourceModal from "./components/SourceModal"

// ── System theme hook ─────────────────────────────────────
function useSystemTheme() {
  const [isDark, setIsDark] = useState(
    () => window.matchMedia("(prefers-color-scheme: dark)").matches
  )
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)")
    const fn = e => setIsDark(e.matches)
    mq.addEventListener("change", fn)
    return () => mq.removeEventListener("change", fn)
  }, [])
  return isDark
}

const VALID_THEMES = new Set(["dark", "light", "system"])

// ── Main App ───────────────────────────────────────────────
export default function App() {
  const [themeMode, setThemeMode] = useState(() => {
    const saved = localStorage.getItem("theme")
    return VALID_THEMES.has(saved) ? saved : "system"
  })
  const systemIsDark = useSystemTheme()
  const [messages, setMessages] = useState([])
  const [question, setQuestion] = useState("")
  const [uploading, setUploading] = useState(false)
  const [uploadedFile, setUploadedFile] = useState(null)
  const [loading, setLoading] = useState(false)
  const [appLoading, setAppLoading] = useState(() => Boolean(localStorage.getItem("token")))
  const [bootError, setBootError] = useState(null)
  const [bootRetryTick, setBootRetryTick] = useState(0)
  const [documents, setDocuments] = useState([])
  const [switching, setSwitching] = useState(false)
  const [processingDocIds, setProcessingDocIds] = useState([])
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 1024)
  const [openMenuId, setOpenMenuId] = useState(null)
  const [sourceModal, setSourceModal] = useState(null)

  const [token, setToken] = useState(() => localStorage.getItem("token"))
  const [user, setUser] = useState(null)
  const activeDocIdRef = useRef(null)
  const chatInputRef = useRef(null)

  useEffect(() => {
    activeDocIdRef.current = uploadedFile?.id || null
  }, [uploadedFile?.id])

  const resolvedTheme = themeMode === "system" ? (systemIsDark ? "dark" : "light") : themeMode
  const t = themes[resolvedTheme]

  // Persist theme and notify router-level listeners for instant cross-route sync.
  useEffect(() => {
    localStorage.setItem("theme", themeMode)
    window.dispatchEvent(new CustomEvent("docmind-theme-change", { detail: { themeMode } }))
  }, [themeMode])

  // Sidebar responsive on breakpoint transitions
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)")
    const sync = (e) => setSidebarOpen(e.matches)
    mq.addEventListener("change", sync)
    return () => mq.removeEventListener("change", sync)
  }, [])

  // Close 3-dot menu on outside click
  useEffect(() => {
    if (!openMenuId) return
    const close = () => setOpenMenuId(null)
    window.addEventListener("click", close)
    return () => window.removeEventListener("click", close)
  }, [openMenuId])

  const handleLogout = useCallback(() => {
    localStorage.removeItem("token")
    setToken(null); setUser(null)
    setMessages([]); setUploadedFile(null); setDocuments([])
    setProcessingDocIds([])
    setBootError(null)
  }, [])

  useEffect(() => {
    const onExpired = () => {
      toast.error("Session expired. Please sign in again.")
      handleLogout()
    }
    window.addEventListener("docmind-auth-expired", onExpired)
    return () => window.removeEventListener("docmind-auth-expired", onExpired)
  }, [handleLogout])

  // On mount / token change: verify token → load history → load documents
  useEffect(() => {
    if (!token) return
    const controller = new AbortController()
    let active = true

    Promise.all([
      axios.get(`${API}/me`, { headers: { Authorization: `Bearer ${token}` }, signal: controller.signal }),
      axios.get(`${API}/history`, { headers: { Authorization: `Bearer ${token}` }, signal: controller.signal }),
      axios.get(`${API}/documents`, { headers: { Authorization: `Bearer ${token}` }, signal: controller.signal }),
    ])
      .then(([meRes, histRes, docsRes]) => {
        if (!active) return
        setBootError(null)
        setUser(meRes.data)
        const { messages: saved, document: savedDoc } = histRes.data
        if (saved?.length > 0) {
          setMessages(saved.map(m => ({
            role: m.type === "human" ? "user" : "ai",
            text: m.content,
            sources: m.sources || [],
            time: formatTimestamp(m.timestamp)
          })))
        } else {
          setMessages([])
        }
        setUploadedFile(savedDoc || null)
        const docs = docsRes.data.documents || []
        setDocuments(docs)
        setProcessingDocIds(docs.filter(d => d.status === "pending").map(d => d.id))
      })
      .catch((err) => {
        if (!active || err.name === "CanceledError" || axios.isCancel(err)) return
        const status = err?.response?.status
        if (status === 401 || status === 403) {
          localStorage.removeItem("token")
          setToken(null)
          setUser(null)
        } else {
          setBootError(
            err?.response?.data?.detail || "Unable to connect to DocMind right now. Check your connection and try again."
          )
        }
      })
      .finally(() => {
        if (active) setAppLoading(false)
      })

    return () => {
      active = false
      controller.abort()
    }
  }, [token, bootRetryTick])

  // Attach token to all axios requests
  useEffect(() => {
    if (token) axios.defaults.headers.common["Authorization"] = `Bearer ${token}`
    else delete axios.defaults.headers.common["Authorization"]
  }, [token])

  // Poll all pending documents so rapid uploads don't lose status tracking.
  useEffect(() => {
    if (processingDocIds.length === 0 || !token) return

    let cancelled = false
    let pollCount = 0
    const MAX_POLLS = 60

    const pollStatuses = async () => {
      if (document.hidden) return
      pollCount += 1
      if (pollCount > MAX_POLLS) {
        clearInterval(interval)
        toast.info("Document indexing is still running. Refresh or reopen in a moment to check status.")
        return
      }

      const checks = await Promise.allSettled(
        processingDocIds.map(async (docId) => {
          const res = await axios.get(`${API}/documents/${docId}/status`)
          return { docId, status: res.data.status }
        })
      )

      if (cancelled) return

      const readyIds = []
      const failedIds = []

      checks.forEach(check => {
        if (check.status !== "fulfilled") return
        if (check.value.status === "ready") readyIds.push(check.value.docId)
        if (check.value.status === "failed") failedIds.push(check.value.docId)
      })

      if (readyIds.length === 0 && failedIds.length === 0) return

      const readySet = new Set(readyIds)
      const failedSet = new Set(failedIds)

      setDocuments(prev => (
        prev
          .filter(d => !failedSet.has(d.id))
          .map(d => (readySet.has(d.id) ? { ...d, status: "ready" } : d))
      ))

      setUploadedFile(prev => {
        if (!prev) return prev
        if (failedSet.has(prev.id)) return null
        if (readySet.has(prev.id)) return { ...prev, status: "ready" }
        return prev
      })

      setProcessingDocIds(prev => prev.filter(id => !readySet.has(id) && !failedSet.has(id)))

      if (readyIds.length > 0) {
        toast.success(
          readyIds.length === 1
            ? "Document indexed and ready! Ask me anything."
            : `${readyIds.length} documents indexed and ready!`
        )
      }

      if (failedIds.length > 0) {
        toast.error(
          failedIds.length === 1
            ? "Indexing failed. Please try uploading again."
            : `Indexing failed for ${failedIds.length} documents. Please try again.`
        )
      }
    }

    const onVisibilityChange = () => {
      if (!document.hidden && !cancelled) pollStatuses()
    }
    document.addEventListener("visibilitychange", onVisibilityChange)

    pollStatuses()
    const interval = setInterval(pollStatuses, 2000)
    return () => {
      cancelled = true
      clearInterval(interval)
      document.removeEventListener("visibilitychange", onVisibilityChange)
    }
  }, [processingDocIds, token])

  // ── Auth ─────────────────────────────────────────────────
  const handleLogin = useCallback((tok, userData) => {
    localStorage.setItem("token", tok)
    setAppLoading(false)
    setBootError(null)
    setToken(tok)
    setUser(userData)
  }, [])

  // ── Upload ───────────────────────────────────────────────
  const uploadPDF = async (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf")
    if (!isPdf) {
      toast.error("Only PDF files are supported.")
      e.target.value = ""
      return
    }
    if (file.size <= 0) {
      toast.error("The selected PDF file is empty.")
      e.target.value = ""
      return
    }
    const maxMb = user?.limits?.max_file_size_mb
    if (typeof maxMb === "number" && maxMb > 0 && file.size > maxMb * 1024 * 1024) {
      toast.error(`File exceeds your ${maxMb} MB plan limit.`)
      e.target.value = ""
      return
    }

    setUploading(true)
    const form = new FormData()
    form.append("file", file)
    try {
      const res = await axios.post(`${API}/upload`, form)
      const filename = res.data.filename || file.name
      const docId = res.data.document_id
      const newDoc = {
        id: docId,
        filename,
        file_path: res.data.file_path,
        uploaded_at: new Date().toISOString(),
        file_size: String(file.size),
        is_active: true,
        status: "pending"
      }
      setDocuments(prev => [newDoc, ...prev.map(d => ({ ...d, is_active: false }))])
      setUploadedFile(newDoc)
      setMessages([{
        role: "system",
        text: `"${filename}" uploaded! Indexing in the background — ready in ~15 seconds.`,
        sources: [],
        time: getTime()
      }])
      setProcessingDocIds(prev => (prev.includes(docId) ? prev : [...prev, docId]))
      if (window.innerWidth < 1024) setSidebarOpen(false)
    } catch (err) {
      const s = err.response?.status
      const d = err.response?.data?.detail
      if (s === 403 && d?.upgrade_required) {
        toast.error(d.message)
        toast.info("Upgrade your plan for more documents!", { duration: 5000 })
      } else if (s === 429) {
        toast.error("Upload limit reached. Please try again later.")
      } else if (typeof d === "string" || d?.message) {
        toast.error(typeof d === "string" ? d : d.message)
      } else {
        toast.error("Upload failed. Check your connection.")
      }
    }
    setUploading(false)
    e.target.value = ""
  }

  // ── Switch document ──────────────────────────────────────
  const switchDocument = async (doc) => {
    if (uploadedFile?.id === doc.id || switching || loading) return
    setOpenMenuId(null)
    if (window.innerWidth < 1024) setSidebarOpen(false)
    setSwitching(true)
    try {
      const res = await axios.post(`${API}/documents/${doc.id}/activate`)
      const { messages: saved = [], document: savedDoc } = res.data
      setUploadedFile(savedDoc)
      setMessages(saved.length > 0
        ? saved.map(m => ({
            role: m.type === "human" ? "user" : "ai",
            text: m.content,
            sources: m.sources || [],
            time: formatTimestamp(m.timestamp)
          }))
        : [{ role: "system", text: `Switched to "${savedDoc.filename}". Ask me anything!`, sources: [], time: getTime() }]
      )
      setDocuments(prev => prev.map(d => ({ ...d, is_active: d.id === doc.id })))
      toast.info(`Switched to "${savedDoc.filename}"`)
    } catch { toast.error("Failed to switch document.") }
    setSwitching(false)
  }

  // ── Document actions ─────────────────────────────────────
  const previewDocument = async (doc, e) => {
    e.stopPropagation()
    const previewWindow = window.open("", "_blank")
    if (previewWindow) previewWindow.opener = null
    try {
      const res = await axios.get(`${API}/files/${doc.id}`)
      const targetUrl = new URL(res.data?.url || "", window.location.origin)
      if (!["http:", "https:"].includes(targetUrl.protocol)) {
        throw new Error("Invalid preview URL")
      }
      if (previewWindow) {
        previewWindow.location.href = targetUrl.href
      } else {
        window.open(targetUrl.href, "_blank", "noopener,noreferrer")
      }
    } catch {
      if (previewWindow) previewWindow.close()
      toast.error("Could not preview document")
    }
  }

  const downloadDocument = async (doc, e) => {
    e.stopPropagation()
    try {
      const res = await axios.get(`${API}/files/${doc.id}/download`, { responseType: "blob" })
      const blobUrl = URL.createObjectURL(res.data)
      const a = document.createElement("a")
      a.href = blobUrl
      a.download = doc.filename || "document.pdf"
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
    } catch { toast.error("Could not download document") }
  }

  const deleteDocument = async (doc, e) => {
    e.stopPropagation()
    if (!window.confirm(`Delete "${doc.filename}"? This cannot be undone.`)) return
    try {
      const res = await axios.delete(`${API}/documents/${doc.id}`)
      setDocuments(prev => prev.filter(d => d.id !== doc.id))
      setProcessingDocIds(prev => prev.filter(id => id !== doc.id))
      if (res.data.new_active) {
        const nextMsgs = res.data.messages || []
        setUploadedFile(res.data.new_active)
        setMessages(nextMsgs.length > 0
          ? nextMsgs.map(m => ({
              role: m.type === "human" ? "user" : "ai",
              text: m.content,
              sources: m.sources || [],
              time: formatTimestamp(m.timestamp)
            }))
          : [{ role: "system", text: `Switched to "${res.data.new_active.filename}".`, sources: [], time: getTime() }]
        )
        setDocuments(prev => prev.map(d => ({ ...d, is_active: d.id === res.data.new_active.id })))
      } else if (uploadedFile?.id === doc.id) {
        setUploadedFile(null)
        setMessages([])
      }
      toast.success(`"${doc.filename}" deleted.`)
    } catch { toast.error("Delete failed.") }
  }

  // ── Send query ───────────────────────────────────────────
  const sendQuery = async (q) => {
    const requestDocId = uploadedFile?.id || null
    setMessages(prev => [...prev, { role: "user", text: q, sources: [], time: getTime() }])
    setQuestion("")
    setLoading(true)
    try {
      const res = await axios.post(`${API}/query`, { question: q })
      if (activeDocIdRef.current !== requestDocId) return
      setMessages(prev => [...prev, {
        role: "ai",
        text: res.data.answer,
        sources: res.data.sources || [],
        time: getTime()
      }])
    } catch (err) {
      if (activeDocIdRef.current !== requestDocId) return
      let msg = "Something went wrong. Please try again."
      const detail = err.response?.data?.detail
      if (err.response?.status === 403 && detail?.upgrade_required) {
        msg = `${detail.message}\n\n[Upgrade your plan](/upgrade) to continue asking questions.`
      } else if (err.response?.status === 429) {
        msg = "Daily query limit reached. Upgrade to Pro for more."
      } else if (typeof detail === "string" && detail) {
        msg = detail
      } else if (detail?.message) {
        msg = detail.message
      }
      setMessages(prev => [...prev, { role: "ai", text: msg, sources: [], time: getTime() }])
    } finally {
      setLoading(false)
    }
  }

  const sendMessage = () => {
    if (!question.trim() || loading) return
    sendQuery(question.trim())
  }

  const userMsgCount = messages.filter(m => m.role === "user").length

  // ── Render ───────────────────────────────────────────────
  return (
    <>
      <AnimatePresence mode="wait">
        {/* Boot screen */}
        {appLoading && (
          <motion.div
            key="boot"
            className="fixed inset-0 flex items-center justify-center"
            initial={{ opacity: 1 }}
            exit={{ opacity: 0, scale: 1.04 }}
            transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.88 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.5, ease: [0.34, 1.56, 0.64, 1] }}
              className="flex flex-col items-center gap-5"
            >
              <div
                className="w-14 h-14 rounded-2xl bg-linear-to-br from-slate-800 to-slate-950 flex items-center justify-center"
                style={{
                  boxShadow: resolvedTheme === "dark"
                    ? "0 0 0 1px rgba(255,255,255,0.08), 0 0 32px rgba(99,102,241,0.3), 0 8px 32px rgba(0,0,0,0.4)"
                    : "0 0 0 1px rgba(255,255,255,0.6), 0 0 32px rgba(99,102,241,0.2), 0 8px 32px rgba(99,102,241,0.1)"
                }}
              >
                <FileText size={22} className="text-white" />
              </div>
              <div className={`w-24 h-0.5 rounded-full overflow-hidden ${resolvedTheme === "dark" ? "bg-white/10" : "bg-black/10"}`}>
                <motion.div
                  initial={{ scaleX: 0 }}
                  animate={{ scaleX: 1 }}
                  transition={{ duration: 2, ease: [0, 0, 0.2, 1] }}
                  className="h-full w-full origin-left bg-gradient-to-r from-indigo-400 to-cyan-400"
                />
              </div>
            </motion.div>
          </motion.div>
        )}

        {/* Auth screen */}
        {!appLoading && !token && (
          <motion.div
            key="auth"
            className="fixed inset-0 overflow-y-auto overscroll-y-contain"
            initial={{ opacity: 0, scale: 0.97, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96 }}
            transition={{ duration: 0.35, ease: [0.4, 0, 1, 1] }}
          >
            <AuthPage onLogin={handleLogin} resolvedTheme={resolvedTheme} />
          </motion.div>
        )}

        {/* Transient boot error fallback */}
        {!appLoading && token && bootError && (
          <motion.div
            key="boot-error"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className={`min-h-[100dvh] flex items-center justify-center px-4 ${t.page}`}
          >
            <div className={`max-w-md w-full rounded-2xl border p-6 text-center ${resolvedTheme === "dark" ? "bg-slate-950/80 border-white/12 text-slate-100" : "bg-white border-slate-200 text-slate-900 shadow-lg"}`}>
              <h2 className="text-lg font-semibold mb-2">Connection issue</h2>
              <p className={`text-sm mb-5 ${t.subtext}`}>{bootError}</p>
              <div className="flex flex-col sm:flex-row gap-2.5 justify-center">
                <button
                  type="button"
                  onClick={() => {
                    setAppLoading(true)
                    setBootError(null)
                    setBootRetryTick(v => v + 1)
                  }}
                  className="px-4 py-2 rounded-xl text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-500 transition-colors cursor-pointer"
                >
                  Retry
                </button>
                <button
                  type="button"
                  onClick={handleLogout}
                  className={`px-4 py-2 rounded-xl text-sm font-medium border transition-colors cursor-pointer ${resolvedTheme === "dark" ? "border-white/15 hover:bg-white/5" : "border-slate-200 hover:bg-slate-50"}`}
                >
                  Sign out
                </button>
              </div>
            </div>
          </motion.div>
        )}

        {/* Main app */}
        {!appLoading && token && !bootError && (
          <motion.div
            key="app"
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, ease: [0.4, 0, 0.2, 1] }}
            className={`h-[100dvh] flex overflow-hidden ${t.page} transition-colors duration-300`}
          >
            <Sidebar
              sidebarOpen={sidebarOpen}
              setSidebarOpen={setSidebarOpen}
              documents={documents}
              switching={switching}
              uploading={uploading}
              resolvedTheme={resolvedTheme}
              t={t}
              user={user}
              onLogout={handleLogout}
              themeMode={themeMode}
              setThemeMode={setThemeMode}
              onUpload={uploadPDF}
              onSwitch={switchDocument}
              onPreview={previewDocument}
              onDownload={downloadDocument}
              onDelete={deleteDocument}
              openMenuId={openMenuId}
              setOpenMenuId={setOpenMenuId}
            />

            {/* Main content */}
            <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
              <ChatHeader
                sidebarOpen={sidebarOpen}
                setSidebarOpen={setSidebarOpen}
                uploadedFile={uploadedFile}
                userMsgCount={userMsgCount}
                resolvedTheme={resolvedTheme}
                t={t}
              />

              <ChatMessages
                messages={messages}
                loading={loading}
                switching={switching}
                documents={documents}
                user={user}
                resolvedTheme={resolvedTheme}
                t={t}
                onSourceClick={setSourceModal}
              />

              {/* Input bar */}
              <div
                className={`shrink-0 border-t ${t.divider} px-3 sm:px-4 pt-3`}
                style={{ paddingBottom: "max(0.75rem, env(safe-area-inset-bottom))" }}
              >
                <QuickActions
                  user={user}
                  uploadedFile={uploadedFile}
                  loading={loading}
                  resolvedTheme={resolvedTheme}
                  t={t}
                  onFillPrompt={(promptText) => {
                    setQuestion(promptText)
                    requestAnimationFrame(() => chatInputRef.current?.focus())
                  }}
                />
                <ChatInput
                  inputRef={chatInputRef}
                  question={question}
                  setQuestion={setQuestion}
                  onSend={sendMessage}
                  uploadedFile={uploadedFile}
                  loading={loading}
                  switching={switching}
                  t={t}
                  resolvedTheme={resolvedTheme}
                />
                <p className={`text-center text-xs ${t.subtext} mt-2 opacity-70`}>
                  Powered by LLaMA-3.3-70b · Pinecone · Cohere
                </p>
              </div>
            </div>

            <SourceModal
              sourceModal={sourceModal}
              resolvedTheme={resolvedTheme}
              onClose={() => setSourceModal(null)}
            />
          </motion.div>
        )}
      </AnimatePresence>

    </>
  )
}
