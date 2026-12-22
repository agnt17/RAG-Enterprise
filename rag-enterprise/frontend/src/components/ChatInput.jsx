import { useEffect, useRef } from "react"
import { motion } from "framer-motion"
import { ArrowUp } from "lucide-react"
import { btnPrimary, fadeInUp } from "../lib/animations"

export default function ChatInput({
  inputRef, question, setQuestion, onSend,
  uploadedFile, loading, switching, t, resolvedTheme
}) {
  const internalRef = useRef(null)
  const textareaRef = inputRef || internalRef
  const isDisabled = !uploadedFile || loading || switching || uploadedFile?.status === "pending"

  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = "auto"
    const nextHeight = Math.min(el.scrollHeight, 144)
    el.style.height = `${nextHeight}px`
    el.style.overflowY = el.scrollHeight > 144 ? "auto" : "hidden"
  }, [question, textareaRef])

  return (
    <motion.div
      {...fadeInUp}
      className="max-w-3xl mx-auto flex gap-2 sm:gap-2.5 items-end"
    >
      <textarea
        ref={textareaRef}
        rows={1}
        aria-label="Ask a question about your document"
        className={`
          flex-1 min-w-0 border rounded-xl px-3.5 sm:px-4 py-2.5 sm:py-3 text-base sm:text-sm outline-none
          resize-none overflow-y-hidden max-h-36 leading-5 transition-colors duration-200
          ${resolvedTheme === "dark" ? "input-glow-dark" : "input-glow-light"}
          ${t.inputBg}
        `}
        placeholder={
          switching                       ? "Switching document..." :
          uploadedFile?.status === "pending" ? "Indexing document, please wait..." :
          uploadedFile                    ? `Ask anything...` :
                                            "Upload a doc to start..."
        }
        value={question}
        onChange={e => setQuestion(e.target.value)}
        onKeyDown={e => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent?.isComposing) {
            e.preventDefault()
            if (!isDisabled && question.trim()) onSend()
          }
        }}
        disabled={isDisabled}
      />

      <motion.button
        type="button"
        aria-label="Send message"
        onClick={onSend}
        disabled={loading || !uploadedFile || !question.trim() || switching || uploadedFile?.status === "pending"}
        {...btnPrimary}
        whileHover={!isDisabled && !loading ? {
          scale: 1.08,
          boxShadow: resolvedTheme === "dark"
            ? "0 4px 16px rgba(10, 132, 255, 0.4)"
            : "0 4px 16px rgba(0, 113, 227, 0.35)"
        } : {}}
        whileTap={!isDisabled ? { scale: 0.91 } : {}}
        className={`
          w-11 h-11 rounded-xl flex items-center justify-center shrink-0
          disabled:opacity-25 disabled:cursor-not-allowed
          transition-colors duration-150
          ${t.sendBtn}
        `}
      >
        {loading ? (
          <span className="flex gap-[3px] items-center">
            <span className="w-1 h-1 rounded-full bg-current animate-pulse-dot" />
            <span className="w-1 h-1 rounded-full bg-current animate-pulse-dot animate-pulse-dot-2" />
            <span className="w-1 h-1 rounded-full bg-current animate-pulse-dot animate-pulse-dot-3" />
          </span>
        ) : (
          <ArrowUp size={16} strokeWidth={2.5} />
        )}
      </motion.button>
    </motion.div>
  )
}
