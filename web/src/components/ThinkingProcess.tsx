import { useEffect, useState } from 'react'

/**
 * The reasoning steps, collapsed into one accordion (DECISIONS 2026-08-07-01).
 *
 * Previously every pipeline stage was a line of text under the composer, so a
 * ten-second query put nine checklist rows on screen and pushed the composer
 * around as they arrived. They are now one row that says what is happening, and
 * the detail is a click away.
 *
 * Still no progress bar. Generation is ~69% of a query and is a single step, so
 * a bar would race to about a third and freeze — which reads as hung. A pulsing
 * dot plus an elapsed count says "working" without implying a position.
 */

export interface Step {
  stage: string
  label: string
}

export interface ThinkingProcessProps {
  /** Live while a question is in flight; collapses to a summary when done. */
  active: boolean
  steps: Step[]
  done: string[]
  /** Total time once finished, for the settled state. */
  totalMs?: number | null
  /** Injectable for tests; real callers use the default. */
  now?: () => number
}

/** Median query is ~10s. Past these, say why rather than sit silent. */
const SLOW_AFTER_SECONDS = 20
const VERY_SLOW_AFTER_SECONDS = 45

export function elapsedNote(seconds: number): string | null {
  if (seconds >= VERY_SLOW_AFTER_SECONDS) {
    return 'The first question after a restart loads the ranking model, which takes a minute or so.'
  }
  if (seconds >= SLOW_AFTER_SECONDS) {
    return 'Longer than usual — a detailed answer takes longer to write.'
  }
  return null
}

export function ThinkingProcess({
  active,
  steps,
  done,
  totalMs,
  now = Date.now,
}: ThinkingProcessProps) {
  const [seconds, setSeconds] = useState(0)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!active) {
      setSeconds(0)
      return
    }
    const startedAt = now()
    // Elapsed is read from the clock rather than counted per tick: a background
    // tab throttles intervals, and a counter would under-report the very wait
    // this exists to report.
    const id = setInterval(() => setSeconds(Math.floor((now() - startedAt) / 1000)), 250)
    return () => clearInterval(id)
  }, [active, now])

  if (!active && steps.length === 0) return null

  const finished = new Set(done)
  // Derived, not tracked: a dropped event cannot leave two steps lit at once.
  const current = active ? steps.find((step) => !finished.has(step.stage)) : undefined
  const note = active ? elapsedNote(seconds) : null

  const headline = active
    ? (current?.label ?? 'Working')
    : `Thinking process · ${steps.length} steps${
        typeof totalMs === 'number' ? ` · ${(totalMs / 1000).toFixed(1)}s` : ''
      }`

  return (
    <div
      data-testid="thinking-process"
      data-active={active || undefined}
      className="mb-3 overflow-hidden rounded-md border border-rule bg-paper shadow-card
        transition-shadow duration-fast hover:shadow-card-hover"
    >
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        data-testid="thinking-toggle"
        className="flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left"
      >
        {active ? (
          <span
            aria-hidden
            data-testid="thinking-pulse"
            className="h-1.5 w-1.5 shrink-0 animate-pulse-soft rounded-full bg-registry"
          />
        ) : (
          <span aria-hidden className="h-1.5 w-1.5 shrink-0 rounded-full bg-ink-subtle" />
        )}

        <span className="min-w-0 flex-1 truncate text-sm text-ink-muted">
          {headline}
          {active ? <span className="ml-2 font-mono text-xs tabular-nums">{seconds}s</span> : null}
        </span>

        <span
          aria-hidden
          className={`shrink-0 text-xs text-ink-subtle transition-transform duration-fast
            ${open ? 'rotate-90' : ''}`}
        >
          ▸
        </span>
      </button>

      {note ? (
        <p className="px-3.5 pb-2 text-xs text-ink-muted" data-testid="thinking-note">
          {note}
        </p>
      ) : null}

      {open && steps.length > 0 ? (
        <ol
          data-testid="thinking-steps"
          className="animate-fade-in border-t border-rule px-3.5 py-2.5"
        >
          {steps.map((step) => {
            const isDone = finished.has(step.stage)
            const isCurrent = current?.stage === step.stage
            return (
              <li
                key={step.stage}
                data-state={isDone ? 'done' : isCurrent ? 'current' : 'waiting'}
                className={`flex items-center gap-2 py-1 text-sm ${
                  isDone ? 'text-ink-muted' : isCurrent ? 'text-ink' : 'text-ink-subtle'
                }`}
              >
                <span aria-hidden className="w-3 shrink-0 text-center text-xs">
                  {isDone ? '✓' : isCurrent ? '·' : ''}
                </span>
                {step.label}
              </li>
            )
          })}
        </ol>
      ) : null}
    </div>
  )
}
