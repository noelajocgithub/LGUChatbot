import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError } from '../../lib/api'

/**
 * Reachable only by typing the URL (§2.7). Nothing in the user bundle links here.
 */
export function AdminLogin() {
  const navigate = useNavigate()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await fetch('/api/admin/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new ApiError(response.status, body?.detail ?? 'Sign in failed')
      }
      navigate('/admin', { replace: true })
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Sign in failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-page px-4">
      <form
        onSubmit={onSubmit}
        className="rule-hairline w-full max-w-sm bg-paper p-6"
        aria-labelledby="signin-heading"
      >
        <h1 id="signin-heading" className="font-display text-lg text-ink">
          Sign in
        </h1>

        <label className="mt-6 block text-sm text-ink-muted" htmlFor="username">
          Username
        </label>
        <input
          id="username"
          name="username"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          className="rule-hairline mt-1 w-full bg-paper px-2 py-1.5 text-base"
        />

        <label className="mt-4 block text-sm text-ink-muted" htmlFor="password">
          Password
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="rule-hairline mt-1 w-full bg-paper px-2 py-1.5 text-base"
        />

        {error ? (
          <p role="alert" className="mt-4 text-sm text-stamp-void">
            {error}
          </p>
        ) : null}

        <button
          type="submit"
          disabled={busy}
          className="mt-6 w-full bg-registry px-3 py-2 text-base text-paper disabled:opacity-60"
        >
          {busy ? 'Signing in' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
