import { useEffect, useState } from 'react'

/**
 * "Still working" feedback, rendered **at the composer**.
 *
 * The previous indicator was a line of text in the transcript area, below the
 * empty state. On a short window that is off-screen, so the only visible signal
 * that anything had happened was the input greying out — which is exactly what
 * a broken input looks like. It was reported as "I cannot chat at the user
 * account"; the system was working and answering, just silently.
 *
 * The elapsed counter is the load-bearing part. A static string cannot be told
 * apart from a frozen page, and a spinner only proves CSS is running. A number
 * that increments proves the app is alive and sets an expectation.
 *
 * No progress bar, deliberately. Generation is 69% of a query and is a single
 * step, so any bar would race to about a third and then freeze for seven
 * seconds — which reads as hung, worse than no bar at all.
 */

export interface Step {
  stage: string
  label: string
}

export interface PendingIndicatorProps {
  active: boolean
  /** Every step, from the stream's `start` event. Empty falls back to the
   *  elapsed counter alone, which is what the blocking endpoint gives. */
  steps?: Step[]
  /** Stage names already finished. */
  done?: string[]
  /** Injectable for tests; real callers use the default. */
  now?: () => number
}

/** Median query is ~10.6s. Past this, say so rather than let it feel stuck. */
const SLOW_AFTER_SECONDS = 20
/** The reranker loads 2.2 GB on a cold start, which no wording can shorten. */
const VERY_SLOW_AFTER_SECONDS = 45

export function elapsedNote(seconds: number): string | null {
  if (seconds >= VERY_SLOW_AFTER_SECONDS) {
    return 'Still going. The first question after a restart loads the ranking model, which takes a minute or so.'
  }
  if (seconds >= SLOW_AFTER_SECONDS) {
    return 'Longer than usual — a detailed answer takes longer to write.'
  }
  return null
}

export function PendingIndicator({
  active,
  steps = [],
  done = [],
  now = Date.now,
}: PendingIndicatorProps) {
  const [seconds, setSeconds] = useState(0)

  useEffect(() => {
    if (!active) {
      setSeconds(0)
      return
    }
    const startedAt = now()
    // Tick from a wall-clock delta rather than incrementing a counter: a
    // background tab throttles timers, and a counter would then under-report
    // the wait it exists to report.
    const id = setInterval(() => setSeconds(Math.floor((now() - startedAt) / 1000)), 250)
    return () => clearInterval(id)
  }, [active, now])

  if (!active) return null

  const note = elapsedNote(seconds)
  const finished = new Set(done)
  // The first step not yet reported is the one running now. Derived rather
  // than tracked so a dropped event cannot leave two steps lit at once.
  const current = steps.find((step) => !finished.has(step.stage))

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="pending-indicator"
      className="mx-auto max-w-chat px-4 pt-3 text-ink-muted"
    >
      <div className="flex items-baseline gap-2 text-base">
        <span>{current ? current.label : 'Searching the record'}…</span>
        <span className="font-mono text-sm tabular-nums">{seconds}s</span>
        {note ? <span className="text-sm">{note}</span> : null}
      </div>

      {steps.length > 0 ? (
        <ol data-testid="pending-steps" className="mt-1 flex flex-wrap gap-x-3 text-xs">
          {steps.map((step) => {
            const isDone = finished.has(step.stage)
            const isCurrent = current?.stage === step.stage
            return (
              <li
                key={step.stage}
                data-state={isDone ? 'done' : isCurrent ? 'current' : 'waiting'}
                className={
                  isDone ? 'text-ink-muted' : isCurrent ? 'text-registry' : 'text-ink-muted/40'
                }
              >
                {isDone ? '✓ ' : ''}
                {step.label}
              </li>
            )
          })}
        </ol>
      ) : null}
    </div>
  )
}
