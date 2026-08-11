import type { JobRow } from '../lib/adminApi'

/**
 * Live ingest progress: **Progress · Current Activity · Metrics**.
 *
 * Three columns because they answer three different questions, and a single
 * percentage answers none of them well: *how far along*, *what is it doing
 * right now*, and *how much work is there in total*. A bar alone cannot
 * distinguish a slow job from a stuck one; "370 / 598" moving can.
 *
 * Every number is real. `items_done` / `items_total` are written by the ingest
 * service as it embeds each batch — the same two numbers it has always used to
 * derive the percentage — and `stage_detail` is written as a sentence for a
 * person rather than a log line.
 */

/** Four-stop gradient: blue → red → yellow → white, per the operator's brief. */
const GRADIENT = 'linear-gradient(90deg, #2563EB 0%, #DC2626 38%, #FACC15 72%, #FFFFFF 100%)'

/** States that mean work is still happening. Anything else is terminal. */
const RUNNING = new Set(['queued', 'parsing', 'extracting_metadata', 'chunking', 'embedding'])

export function isRunning(job: JobRow): boolean {
  return RUNNING.has(job.state)
}

/**
 * Should the admin keep polling the job list?
 *
 * The `uploading` half is the one that matters. Deciding purely from the job
 * data is a chicken-and-egg trap: at the instant an upload begins, the cached
 * list contains no running job, so polling never starts, so the running job is
 * never observed. The card then sits on "Starting…" for the entire ingest and
 * jumps straight to done — which is exactly what it did.
 */
export function shouldPollJobs(uploading: boolean, jobs: JobRow[]): boolean {
  return uploading || jobs.some(isRunning)
}

/** Sentence case, so a raw state name never reaches the operator. */
const STATE_LABEL: Record<string, string> = {
  queued: 'Queued',
  parsing: 'Parsing the document',
  extracting_metadata: 'Extracting metadata',
  chunking: 'Chunking',
  embedding: 'Embedding',
  done: 'Finished',
  failed: 'Failed',
  needs_review: 'Needs review',
}

export function activityOf(job: JobRow): string {
  // `stage_detail` is the specific line ("Embedding chunk 370 of 598"); the
  // state is the fallback when a stage has not written one yet.
  return job.stage_detail || STATE_LABEL[job.state] || job.state
}

export function percentOf(job: JobRow): number {
  if (typeof job.progress === 'number')
    return Math.round(Math.min(1, Math.max(0, job.progress)) * 100)
  return 0
}

export interface LiveProgressCardProps {
  job: JobRow
}

export function LiveProgressCard({ job }: LiveProgressCardProps) {
  const percent = percentOf(job)
  const running = isRunning(job)
  const hasCounts = typeof job.items_done === 'number' && typeof job.items_total === 'number'

  return (
    <section
      data-testid="live-progress"
      data-state={job.state}
      className="rounded-md border border-rule bg-paper p-4 shadow-card"
    >
      <p className="mb-3 truncate font-mono text-xs text-ink-muted">{job.filename}</p>

      <div className="grid gap-6 sm:grid-cols-3">
        {/* -- Progress -------------------------------------------------- */}
        <div>
          <h3 className="border-b border-rule pb-2 text-sm text-ink-muted">Progress</h3>
          <div className="mt-3 flex items-center gap-3">
            <div
              role="progressbar"
              aria-valuenow={percent}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Ingest progress"
              data-testid="progress-bar"
              className="h-2.5 flex-1 overflow-hidden rounded-full bg-page"
            >
              <div
                data-testid="progress-fill"
                style={{ width: `${percent}%`, backgroundImage: GRADIENT }}
                className={`h-full rounded-full transition-[width] duration-500 ease-out
                  ${running ? 'animate-pulse-soft' : ''}`}
              />
            </div>
            <span className="shrink-0 font-mono text-base font-semibold tabular-nums text-ink">
              {percent}%
            </span>
          </div>
        </div>

        {/* -- Current Activity ------------------------------------------ */}
        <div className="min-w-0">
          <h3 className="border-b border-rule pb-2 text-sm text-ink-muted">Current Activity</h3>
          <p data-testid="progress-activity" className="mt-3 truncate text-base text-ink">
            {activityOf(job)}
            {running ? '…' : ''}
          </p>
        </div>

        {/* -- Metrics ---------------------------------------------------- */}
        <div>
          <h3 className="border-b border-rule pb-2 text-sm text-ink-muted">Metrics</h3>
          <p data-testid="progress-metrics" className="mt-3 text-base text-ink">
            {hasCounts ? (
              <>
                <span className="font-semibold tabular-nums">
                  {job.items_done} / {job.items_total}
                </span>{' '}
                <span className="text-ink-muted">chunks embedded</span>
              </>
            ) : (
              // Honest about not knowing yet. A "0 / 0" would read as a stalled
              // job rather than one that has not counted its work.
              <span className="text-ink-muted">counting…</span>
            )}
          </p>
        </div>
      </div>

      {job.error ? (
        <p role="alert" data-testid="progress-error" className="mt-3 text-sm text-stamp-void">
          {job.error}
        </p>
      ) : null}
    </section>
  )
}
