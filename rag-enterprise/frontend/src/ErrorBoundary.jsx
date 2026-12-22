import React from "react"
import ServerErrorPage from "./ServerErrorPage"

function resolveStoredTheme() {
  try {
    const mode = localStorage.getItem("theme") || "system"
    if (mode === "light" || mode === "dark") return mode
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"
  } catch {
    return "dark"
  }
}

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false, error: null }
  }

  static getDerivedStateFromError(error) {
    const message = error instanceof Error ? error.message : String(error || "Unexpected error")
    return { hasError: true, error: message }
  }

  componentDidCatch(error, errorInfo) {
    console.error("ErrorBoundary caught an error:", error, errorInfo)
  }

  render() {
    if (this.state.hasError) {
      return (
        <ServerErrorPage
          error={this.state.error}
          resolvedTheme={this.props.resolvedTheme || resolveStoredTheme()}
          onReset={() => this.setState({ hasError: false, error: null })}
        />
      )
    }

    return this.props.children
  }
}
