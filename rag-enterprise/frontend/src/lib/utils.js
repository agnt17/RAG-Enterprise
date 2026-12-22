function normalizeUtcIso(isoString) {
  if (!isoString || typeof isoString !== "string") return isoString
  const trimmed = isoString.trim()
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$/.test(trimmed)) {
    return `${trimmed}Z`
  }
  return trimmed
}

export function getTime() {
  return new Date().toLocaleString([], {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  })
}

export function formatTimestamp(isoString) {
  if (!isoString) return ""
  const date = new Date(normalizeUtcIso(isoString))
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleString([], {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  })
}

export function formatDate(iso) {
  if (!iso) return ""
  const date = new Date(normalizeUtcIso(iso))
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short" })
}

export function formatSize(bytes) {
  if (bytes === null || bytes === undefined || bytes === "") return ""
  const b = Number.parseInt(bytes, 10)
  if (!Number.isFinite(b) || b <= 0) return ""
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(0)} KB`
  return `${(b / (1024 * 1024)).toFixed(1)} MB`
}
