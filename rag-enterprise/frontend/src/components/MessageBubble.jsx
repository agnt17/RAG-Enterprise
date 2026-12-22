import { Children, Fragment } from "react"
import { motion } from "framer-motion"
import { useNavigate } from "react-router-dom"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { Bookmark } from "lucide-react"
import { dur } from "../lib/animations"

function renderSafeLineBreaks(children) {
  return Children.map(children, (child, childIdx) => {
    if (typeof child !== "string") return child
    if (!/<br\s*\/?>/i.test(child)) return child
    const parts = child.split(/<br\s*\/?>/i)
    return (
      <Fragment key={`seg-${childIdx}`}>
        {parts.map((part, idx) => (
          <Fragment key={idx}>
            {part}
            {idx < parts.length - 1 && <br />}
          </Fragment>
        ))}
      </Fragment>
    )
  })
}

export default function MessageBubble({ msg, user, resolvedTheme, t, onSourceClick }) {
  const navigate = useNavigate()
  const isDark = resolvedTheme === "dark"

  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ type: "spring", stiffness: 280, damping: 24 }}
      className={`flex gap-2.5 sm:gap-3 ${msg.role === "user" ? "flex-row-reverse" : ""}`}
    >
      {/* Avatar */}
      {msg.role !== "system" && (
        <div className={`w-7 h-7 rounded-xl shrink-0 flex items-center justify-center text-xs font-bold mt-0.5 border
          ${msg.role === "user" ? t.avatarUser : t.avatarAi}`}>
          {msg.role === "user" ? (user?.name?.[0]?.toUpperCase() || "U") : "AI"}
        </div>
      )}

      {/* Bubble */}
      <div className={msg.role === "system" ? "w-full min-w-0" : "max-w-[88%] sm:max-w-[80%] min-w-0"}>
        <div className={`px-4 py-3 rounded-2xl text-sm leading-relaxed overflow-hidden break-words
          ${msg.role === "user"   ? `${t.msgUser} whitespace-pre-wrap` :
            msg.role === "system" ? `${t.msgSystem} whitespace-pre-wrap` :
                                    t.msgAi}`}>

          {msg.role === "ai" ? (
            <>
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                disallowedElements={["img"]}
                components={{
                  h1: ({ children }) => <h1 className="text-lg font-bold mt-3 mb-2 first:mt-0 break-words">{renderSafeLineBreaks(children)}</h1>,
                  h2: ({ children }) => <h2 className="text-base font-bold mt-3 mb-1.5 first:mt-0 break-words">{renderSafeLineBreaks(children)}</h2>,
                  h3: ({ children }) => <h3 className="text-sm font-bold mt-2.5 mb-1 first:mt-0 break-words">{renderSafeLineBreaks(children)}</h3>,
                  h4: ({ children }) => <h4 className="text-sm font-semibold mt-2 mb-1 first:mt-0 break-words">{renderSafeLineBreaks(children)}</h4>,
                  hr: () => <hr className={`my-3 border-t ${isDark ? "border-white/12" : "border-slate-200"}`} />,
                  p: ({ children }) => <p className="mb-2 last:mb-0 break-words">{renderSafeLineBreaks(children)}</p>,
                  strong: ({ children }) => <strong className="font-semibold">{renderSafeLineBreaks(children)}</strong>,
                  em: ({ children }) => <em className="italic">{renderSafeLineBreaks(children)}</em>,
                  ul: ({ children }) => <ul className="list-disc pl-5 space-y-1 my-2">{children}</ul>,
                  ol: ({ children }) => <ol className="list-decimal pl-5 space-y-1 my-2">{children}</ol>,
                  li: ({ children }) => <li className="break-words">{renderSafeLineBreaks(children)}</li>,
                  table: ({ children }) => (
                    <div className={`my-3 w-full overflow-x-auto rounded-xl border ${isDark ? "border-white/12 bg-black/25" : "border-slate-200 bg-white/80"}`}>
                      <table className="w-full min-w-[420px] border-collapse text-left text-xs sm:text-sm">
                        {children}
                      </table>
                    </div>
                  ),
                  thead: ({ children }) => (
                    <thead className={isDark ? "bg-white/8 text-slate-100" : "bg-slate-100/90 text-slate-900"}>
                      {children}
                    </thead>
                  ),
                  tbody: ({ children }) => <tbody>{children}</tbody>,
                  tr: ({ children }) => (
                    <tr className={`border-b last:border-b-0 ${isDark ? "border-white/10" : "border-slate-200/80"}`}>
                      {children}
                    </tr>
                  ),
                  th: ({ children }) => (
                    <th className={`px-3 py-2 font-semibold align-top whitespace-nowrap border-r last:border-r-0 ${isDark ? "border-white/10" : "border-slate-200/80"}`}>
                      {renderSafeLineBreaks(children)}
                    </th>
                  ),
                  td: ({ children }) => (
                    <td className={`px-3 py-2 align-top leading-relaxed break-words border-r last:border-r-0 ${isDark ? "border-white/10" : "border-slate-200/80"}`}>
                      {renderSafeLineBreaks(children)}
                    </td>
                  ),
                  blockquote: ({ children }) => (
                    <blockquote className={`my-2 border-l-2 pl-3 italic ${isDark ? "border-sky-400/50 text-slate-300" : "border-sky-500/60 text-slate-600"}`}>
                      {renderSafeLineBreaks(children)}
                    </blockquote>
                  ),
                  pre: ({ children }) => (
                    <pre className={`my-2 overflow-x-auto rounded-xl p-3 text-xs ${isDark ? "bg-black/40 text-slate-200" : "bg-slate-100 text-slate-800"}`}>
                      {children}
                    </pre>
                  ),
                  code: ({ className, children, ...props }) => {
                    const isBlock = Boolean(className)
                    if (isBlock) {
                      return <code className={className} {...props}>{children}</code>
                    }
                    return (
                      <code className={`rounded px-1.5 py-0.5 font-mono text-xs ${isDark ? "bg-white/10 text-sky-300" : "bg-slate-100 text-sky-700"}`}>
                        {children}
                      </code>
                    )
                  },
                  a: ({ href, children }) => {
                    const url = typeof href === "string" ? href.trim() : ""
                    if (url.startsWith("/")) {
                      return (
                        <button
                          type="button"
                          onClick={() => navigate(url)}
                          className={`underline font-medium cursor-pointer ${isDark ? "text-sky-400 hover:text-sky-300" : "text-[#0071e3] hover:text-sky-700"}`}
                        >
                          {children}
                        </button>
                      )
                    }
                    const isSafeExternal = /^https?:\/\//i.test(url) || /^mailto:/i.test(url)
                    if (!isSafeExternal) return <span>{children}</span>
                    return (
                      <a
                        href={url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={`underline font-medium break-all ${isDark ? "text-sky-400 hover:text-sky-300" : "text-[#0071e3] hover:text-sky-700"}`}
                      >
                        {children}
                      </a>
                    )
                  },
                }}
              >
                {msg.text}
              </ReactMarkdown>

              {/* Source citations */}
              {msg.sources?.length > 0 && (
                <div className={`mt-3 pt-3 border-t flex flex-wrap items-center gap-1.5 ${t.citationDivider}`}>
                  <span className={`text-xs ${t.subtext} flex items-center gap-1`}>
                    <Bookmark size={11} /> Sources:
                  </span>
                  {msg.sources.map((s, idx) => (
                    <motion.button
                      key={idx}
                      type="button"
                      onClick={() => onSourceClick(s)}
                      whileHover={{ scale: 1.06 }}
                      whileTap={{ scale: 0.94 }}
                      transition={{ type: "spring", stiffness: 400, damping: 25 }}
                      className={`text-xs px-2.5 py-1 rounded-full font-mono cursor-pointer
                        ${resolvedTheme === "dark"
                          ? "bg-blue-900/30 text-blue-400 hover:bg-blue-800/50 border border-blue-700/40"
                          : "bg-blue-50 text-blue-600 hover:bg-blue-100 border border-blue-200/60"
                        }`}
                    >
                      Page {s.page}
                    </motion.button>
                  ))}
                </div>
              )}
            </>
          ) : msg.text}
        </div>

        {/* Timestamp — fades in after bubble */}
        {msg.time && (
          <motion.p
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.18, duration: dur.slow }}
            className={`text-xs ${t.subtext} mt-1 ${msg.role === "user" ? "text-right" : ""}`}
          >
            {msg.time}
          </motion.p>
        )}
      </div>
    </motion.div>
  )
}
