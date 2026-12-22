import axios from "axios"

export const API = (
  import.meta.env.PROD
    ? (import.meta.env.VITE_API_URL || "")
    : (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000")
).replace(/\/$/, "")

const AUTH_EXEMPT_PATHS = ["/login", "/register", "/verify-email", "/resend-verification", "/auth/google"]

axios.interceptors.request.use((config) => {
  const token = localStorage.getItem("token")
  if (token && !config.headers?.Authorization) {
    config.headers = config.headers || {}
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

axios.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status
    const url = error?.config?.url || ""
    const isAuthCall = AUTH_EXEMPT_PATHS.some((path) => url.includes(path))
    if (status === 401 && !isAuthCall && localStorage.getItem("token")) {
      localStorage.removeItem("token")
      delete axios.defaults.headers.common["Authorization"]
      window.dispatchEvent(new CustomEvent("docmind-auth-expired"))
    }
    return Promise.reject(error)
  }
)

export default axios
