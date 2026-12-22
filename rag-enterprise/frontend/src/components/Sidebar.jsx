import { useEffect, useRef, useState } from "react"
import { motion, AnimatePresence } from "framer-motion"
import { FileText, Plus, FolderOpen, X } from "lucide-react"
import { Spinner } from "../Loader"
import DocumentRow from "./DocumentRow"
import ProfileDropdown from "../ProfileDropdown"
import { staggerContainer, staggerItem, btnSubtle, btnIcon, fadeIn } from "../lib/animations"

export default function Sidebar({
  sidebarOpen, setSidebarOpen,
  documents, switching,
  uploading, resolvedTheme, t,
  user, onLogout, themeMode, setThemeMode,
  onUpload, onSwitch, onPreview, onDownload, onDelete,
  openMenuId, setOpenMenuId
}) {
  const fileRef = useRef()
  const touchStartRef = useRef(null)
  const [isDesktop, setIsDesktop] = useState(() => window.innerWidth >= 1024)

  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)")
    const onChange = (e) => setIsDesktop(e.matches)
    mq.addEventListener("change", onChange)
    return () => mq.removeEventListener("change", onChange)
  }, [])

  useEffect(() => {
    if (!sidebarOpen || isDesktop) return
    const onKeyDown = (e) => {
      if (e.key === "Escape") setSidebarOpen(false)
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [sidebarOpen, isDesktop, setSidebarOpen])

  const handleTouchStart = (e) => {
    if (isDesktop || !e.touches?.[0]) return
    touchStartRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY }
  }

  const handleTouchEnd = (e) => {
    if (isDesktop || !touchStartRef.current || !e.changedTouches?.[0]) return
    const dx = e.changedTouches[0].clientX - touchStartRef.current.x
    const dy = e.changedTouches[0].clientY - touchStartRef.current.y
    touchStartRef.current = null
    if (dx < -56 && Math.abs(dx) > Math.abs(dy)) {
      setSidebarOpen(false)
    }
  }

  return (
    <>
      {/* Mobile overlay */}
      <AnimatePresence>
        {sidebarOpen && (
          <motion.button
            type="button"
            {...fadeIn}
            onClick={() => setSidebarOpen(false)}
            className="fixed inset-0 z-30 bg-black/40 backdrop-blur-sm lg:hidden"
            aria-label="Close sidebar"
          />
        )}
      </AnimatePresence>

      <aside
        inert={!sidebarOpen}
        onTouchStart={handleTouchStart}
        onTouchEnd={handleTouchEnd}
        className={`
          ${sidebarOpen
            ? "translate-x-0 lg:w-72"
            : "-translate-x-full lg:translate-x-0 lg:w-0 lg:overflow-hidden lg:border-r-0"}
          w-[min(88vw,18rem)] sm:w-72 fixed lg:static z-40 h-[100dvh]
          shrink-0 flex flex-col border-r
          transition-[transform,width] duration-300 ease-in-out
          ${t.sidebar}
        `}
      >
        <div className="flex flex-col h-full w-[min(88vw,18rem)] sm:w-72 shrink-0">
          {/* Logo */}
          <div className="shrink-0 px-4 pt-5 pb-4">
            <div className="flex items-center justify-between gap-2 mb-5">
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-8 h-8 rounded-xl bg-linear-to-br from-slate-800 to-slate-900 flex items-center justify-center shrink-0 shadow-lg">
                  <FileText size={16} className="text-white" />
                </div>
                <div className="min-w-0">
                  <p className={`text-sm font-bold tracking-tight ${t.title}`}>DocMind AI</p>
                  <p className={`text-xs ${t.subtext}`}>Document Intelligence</p>
                </div>
              </div>
              <motion.button
                type="button"
                onClick={() => setSidebarOpen(false)}
                aria-label="Close sidebar"
                {...btnIcon}
                className={`lg:hidden w-8 h-8 rounded-lg flex items-center justify-center shrink-0 transition-colors duration-150 ${resolvedTheme === "dark" ? "hover:bg-white/10 text-slate-300" : "hover:bg-slate-100 text-slate-600"}`}
              >
                <X size={16} />
              </motion.button>
            </div>

            {/* Upload button */}
            <input ref={fileRef} type="file" accept=".pdf" className="hidden" onChange={onUpload} />
            <motion.button
              type="button"
              onClick={() => !uploading && fileRef.current.click()}
              disabled={uploading}
              {...btnSubtle}
              className={`w-full flex items-center justify-center gap-2 px-3 py-2.5 rounded-xl text-xs font-semibold
                border transition-colors duration-200
                ${uploading ? "border-blue-300/50 bg-blue-50/50 text-blue-500 cursor-wait" : t.uploadIdle}`}
            >
              {uploading
                ? <><Spinner size="xs" /> Uploading...</>
                : <><Plus size={14} /> Upload New Document</>
              }
            </motion.button>
          </div>

        {/* Document list — scrolls, profile section stays pinned at bottom */}
        <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-2 pt-2 pb-2">
          {documents.length > 0 ? (
            <>
              <p className={`text-xs font-semibold uppercase tracking-wider px-2 mb-2 ${t.subtext}`}>
                Documents · {documents.length}
              </p>
              <motion.div
                className="flex flex-col gap-0.5"
                variants={staggerContainer}
                initial="initial"
                animate="animate"
              >
                {documents.map(doc => (
                  <DocumentRow
                    key={doc.id}
                    doc={doc}
                    isActive={doc.is_active}
                    resolvedTheme={resolvedTheme}
                    t={t}
                    onSwitch={onSwitch}
                    onPreview={onPreview}
                    onDownload={onDownload}
                    onDelete={onDelete}
                    openMenuId={openMenuId}
                    setOpenMenuId={setOpenMenuId}
                    switching={switching}
                  />
                ))}
              </motion.div>
            </>
          ) : (
            <motion.div
              variants={staggerItem}
              initial="initial"
              animate="animate"
              className="flex flex-col items-center justify-center py-8 px-4 text-center gap-2"
            >
              <div className={`w-10 h-10 rounded-xl flex items-center justify-center ${t.emptyIconBg}`}>
                <FolderOpen size={20} stroke={resolvedTheme === "dark" ? "#9ca3af" : "#86868b"} />
              </div>
              <p className={`text-xs ${t.subtext}`}>No documents yet</p>
              <p className={`text-xs ${t.subtext} opacity-60`}>Upload a PDF to get started</p>
            </motion.div>
          )}
        </div>

        {/* Bottom — user profile */}
        <div
          className={`shrink-0 border-t ${t.divider} p-3 ${resolvedTheme === "dark" ? "bg-black/25 backdrop-blur-xl" : "bg-white/75 backdrop-blur-xl"}`}
          style={{ paddingBottom: "max(0.75rem, env(safe-area-inset-bottom))" }}
        >
          <ProfileDropdown
            user={user}
            onLogout={onLogout}
            resolvedTheme={resolvedTheme}
            themeMode={themeMode}
            setThemeMode={setThemeMode}
          />
        </div>
        </div>
      </aside>
    </>
  )
}
