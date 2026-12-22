import { useEffect, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { motion } from "framer-motion"
import { Spinner } from "../Loader"
import { Check, File, MoreVertical, Eye, Download, Trash2 } from "lucide-react"
import { formatDate, formatSize } from "../lib/utils"
import { staggerItemLeft, dropdownVariants, ease } from "../lib/animations"

export default function DocumentRow({
  doc, isActive, resolvedTheme, t,
  onSwitch, onPreview, onDownload, onDelete,
  openMenuId, setOpenMenuId, switching
}) {
  const isPending = doc.status === "pending"
  const actionButtonRef = useRef(null)
  const [menuPosition, setMenuPosition] = useState({ top: 0, left: 0 })
  const isOpen = openMenuId === doc.id

  const computeMenuPosition = () => {
    if (!actionButtonRef.current) return
    const rect = actionButtonRef.current.getBoundingClientRect()
    const menuWidth = 144
    const menuHeight = 132
    const margin = 8
    const fitsRight = rect.right + margin + menuWidth <= window.innerWidth - margin
    const left = fitsRight
      ? rect.right + margin
      : Math.max(margin, rect.left - menuWidth - margin)
    const centeredTop = rect.top + rect.height / 2 - menuHeight / 2
    const top = Math.min(Math.max(margin, centeredTop), window.innerHeight - menuHeight - margin)
    setMenuPosition({ top, left })
  }

  useEffect(() => {
    if (!isOpen) return
    const closeMenu = () => setOpenMenuId(null)
    const onKeyDown = (e) => {
      if (e.key === "Escape") closeMenu()
    }
    window.addEventListener("resize", closeMenu)
    window.addEventListener("scroll", closeMenu, true)
    window.addEventListener("keydown", onKeyDown)
    return () => {
      window.removeEventListener("resize", closeMenu)
      window.removeEventListener("scroll", closeMenu, true)
      window.removeEventListener("keydown", onKeyDown)
    }
  }, [isOpen, setOpenMenuId])

  return (
    <motion.div
      variants={staggerItemLeft}
      layout
      role="button"
      tabIndex={isPending ? -1 : 0}
      aria-disabled={isPending}
      onClick={() => !switching && !isPending && onSwitch(doc)}
      onKeyDown={e => {
        if ((e.key === "Enter" || e.key === " ") && !switching && !isPending) {
          e.preventDefault()
          onSwitch(doc)
        }
      }}
      whileHover={!isActive && !isPending ? { x: 2 } : {}}
      transition={ease.springGentle}
      className={`group relative flex items-start gap-2.5 px-2.5 py-2.5 rounded-xl outline-none focus-visible:ring-2 focus-visible:ring-sky-500/60
        ${isPending ? "cursor-default opacity-60" : "cursor-pointer"}
        transition-colors duration-150
        ${isActive ? t.docRowActive : t.docRow}`}
    >
      {/* File icon */}
      <div className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 mt-0.5 transition-colors duration-150
        ${isActive ? "bg-blue-500/15" : t.fileIconBg}`}>
        {isPending
          ? <Spinner size="xs" />
          : isActive
            ? <Check size={13} className="text-emerald-500" strokeWidth={2.5} />
            : <File size={14} stroke={resolvedTheme === "dark" ? "#9ca3af" : "#86868b"} />
        }
      </div>

      {/* Name + meta */}
      <div className="flex-1 min-w-0 pr-1">
        <p className={`text-xs font-medium truncate leading-tight
          ${isActive
            ? resolvedTheme === "dark" ? "text-[#0a84ff]" : "text-[#0071e3]"
            : t.label}`}>
          {doc.filename}
        </p>
        <p className={`text-xs mt-0.5 ${isPending ? "text-blue-400" : t.subtext}`}>
          {isPending
            ? "Indexing..."
            : `${formatDate(doc.uploaded_at)}${doc.file_size ? ` · ${formatSize(doc.file_size)}` : ""}`
          }
        </p>
      </div>

      {/* 3-dot menu */}
      <div className="relative shrink-0" onClick={e => e.stopPropagation()}>
        <motion.button
          ref={actionButtonRef}
          type="button"
          aria-label={`Actions for ${doc.filename}`}
          aria-haspopup="menu"
          aria-expanded={isOpen}
          onClick={e => {
            e.stopPropagation()
            if (isOpen) {
              setOpenMenuId(null)
            } else {
              computeMenuPosition()
              setOpenMenuId(doc.id)
            }
          }}
          whileHover={{ scale: 1.12 }}
          whileTap={{ scale: 0.88 }}
          transition={ease.springBouncy}
          className={`w-8 h-8 sm:w-7 sm:h-7 rounded-md flex items-center justify-center
            opacity-80 [@media(hover:none)]:opacity-95 ${isOpen ? "lg:opacity-100" : "lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100"} transition-opacity duration-150 ${t.docAction}`}
        >
          <MoreVertical size={14} />
        </motion.button>

        {isOpen && createPortal(
          <motion.div
            role="menu"
            {...dropdownVariants}
            style={{ top: `${menuPosition.top}px`, left: `${menuPosition.left}px` }}
            onClick={e => e.stopPropagation()}
            className={`fixed z-[80] w-36 rounded-xl border shadow-xl overflow-hidden ${t.dropdownBg}`}
          >
            {[
              { label: "Preview",  icon: <Eye size={12} />,      action: onPreview,  cls: t.docAction },
              { label: "Download", icon: <Download size={12} />,  action: onDownload, cls: t.docAction },
              null,
              { label: "Delete",   icon: <Trash2 size={12} />,    action: onDelete,   cls: t.docActionDel },
            ].map((item, i) =>
              item === null
                ? <div key={i} className={`h-px mx-2 my-0.5 ${t.divider}`} />
                : (
                  <motion.button
                    key={item.label}
                    type="button"
                    role="menuitem"
                    whileHover={{ x: 3 }}
                    transition={ease.springGentle}
                    onClick={e => { item.action(doc, e); setOpenMenuId(null) }}
                    className={`w-full flex items-center gap-2.5 px-3 py-2 text-xs font-medium transition-colors duration-100 ${item.cls}`}
                  >
                    {item.icon} {item.label}
                  </motion.button>
                )
            )}
          </motion.div>,
          document.body
        )}
      </div>
    </motion.div>
  )
}
