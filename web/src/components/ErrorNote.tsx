import { ApiError } from '../lib/api'

/**
 * A failed request, said out loud.
 *
 * Every admin panel has actions whose failure is otherwise invisible: a delete
 * that 500s leaves the row on screen, a list that fails to load renders as
 * "nothing here yet". Both read as a working system reporting an empty result,
 * which is the one thing they are not.
 */
export interface ErrorNoteProps {
  error: unknown
  /** Shown when the failure is not an `ApiError` — a network drop, say. */
  fallback: string
}

export function ErrorNote({ error, fallback }: ErrorNoteProps) {
  if (!error) return null
  const detail = error instanceof ApiError ? error.message : null
  return (
    <p role="alert" data-testid="error-note" className="text-base text-stamp-void">
      {detail ? `${fallback}: ${detail}` : fallback}
    </p>
  )
}
