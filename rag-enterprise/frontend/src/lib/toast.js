let listeners = []
let dismissListeners = []

function emit(payload) {
  const id = Date.now() + Math.random()
  listeners.forEach(fn => fn({ ...payload, id }))
  return id
}

export const toast = {
  success: (message, opts = {}) => emit({ type: "success", message, duration: opts.duration ?? 4000 }),
  error:   (message, opts = {}) => emit({ type: "error",   message, duration: opts.duration ?? 4000 }),
  loading: (message, opts = {}) => emit({ type: "loading", message, duration: opts.duration ?? 0 }),
  info:    (message, opts = {}) => emit({ type: "info",    message, duration: opts.duration ?? 4000 }),
  dismiss: (id) => dismissListeners.forEach(fn => fn(id)),
}

export function subscribeToasts(onAdd, onDismiss) {
  listeners.push(onAdd)
  dismissListeners.push(onDismiss)
  return () => {
    listeners = listeners.filter(fn => fn !== onAdd)
    dismissListeners = dismissListeners.filter(fn => fn !== onDismiss)
  }
}
