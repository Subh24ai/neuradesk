import { Component, type ErrorInfo, type ReactNode } from 'react'
import { clearAuth } from '../lib/auth'
import { Button, Logo } from './ui'

interface State { error: Error | null }

/** The last resort when a page breaks: say so, and offer a way back in. */
export default class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Uncaught error:', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <main className="mx-auto flex min-h-screen max-w-[460px] flex-col justify-center px-5 py-10">
        <Logo />
        <h1 className="display mt-8 text-[32px]">This page stopped working</h1>
        <p className="mt-3 text-ink-soft">Your requests are safe. Reload the page to carry on. If it happens again, sign in again to start fresh.</p>
        <div className="mt-7 flex flex-wrap gap-2">
          <Button icon="refresh" onClick={() => window.location.reload()}>Reload</Button>
          <Button variant="secondary" onClick={() => { clearAuth(); window.location.hash = ''; window.location.reload() }}>Sign in again</Button>
        </div>
        {error.message && (
          <details className="mt-10 text-sm text-ink-mute">
            <summary className="cursor-pointer font-semibold">Details for your support team</summary>
            <p className="mt-2 break-words rounded-lg border border-line bg-white p-3">{error.message}</p>
          </details>
        )}
      </main>
    )
  }
}
