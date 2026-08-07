/**
 * Per-stage processing time for one query run.
 *
 * The trace has carried `took_ms` on every stage since Phase 1 — the pipeline
 * is nine steps and a single total tells an operator that a query was slow
 * without telling them *which* step was slow, which is the only version of that
 * fact anyone can act on.
 *
 * It is also not a fixed answer. With a local chat model the cross-encoder
 * dominated (~73s of ~110s); with the hosted model generation dominates
 * (~75s of ~89s) and reranking has fallen to under 8s. A breakdown shows that
 * shift; a total hides it.
 */

import { STAGE_LABEL } from './QueryLog'

/** Stage order is taken from the trace, which records execution order. */
export interface TraceStage {
  stage: string
  took_ms?: number | null
}

export interface StageTimingsProps {
  stages: TraceStage[]
}

/** Milliseconds below a second, seconds above it. Nobody tunes by the ms. */
export function formatMs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`
}

export function StageTimings({ stages }: StageTimingsProps) {
  const timed = stages.filter((s) => typeof s.took_ms === 'number')

  if (timed.length === 0) {
    return <p className="text-sm text-ink-muted">This run recorded no stage timings.</p>
  }

  const durations = timed.map((s) => s.took_ms as number)
  const slowest = Math.max(...durations)
  // Summed here rather than taken from `trace.total_ms`, which is *defined* as
  // this same sum (`core/trace.py: total_ms`). Displaying both would imply they
  // could disagree and invite a reader to look for time that does not exist.
  const measured = durations.reduce((sum, ms) => sum + ms, 0)

  return (
    <div>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-rule text-left text-xs text-ink-muted">
            <th className="py-1 pr-3 font-normal">Step</th>
            <th className="py-1 pr-3 text-right font-normal">Time</th>
            <th className="py-1 pr-3 text-right font-normal">Share</th>
            <th className="py-1 font-normal" />
          </tr>
        </thead>
        <tbody data-testid="stage-timings">
          {timed.map((stage, index) => {
            const ms = stage.took_ms as number
            const share = measured > 0 ? (ms / measured) * 100 : 0
            const dominant = ms === slowest
            return (
              <tr key={`${stage.stage}-${index}`} className="border-b border-rule last:border-0">
                <td className={`py-1 pr-3 ${dominant ? 'text-ink' : 'text-ink-muted'}`}>
                  <span className="font-mono text-xs">{stage.stage}</span>
                  <span className="ml-2 text-xs text-ink-muted">
                    {STAGE_LABEL[stage.stage] ?? ''}
                  </span>
                </td>
                <td
                  className={`py-1 pr-3 text-right font-mono text-xs ${
                    dominant ? 'text-ink' : 'text-ink-muted'
                  }`}
                >
                  {formatMs(ms)}
                </td>
                <td className="py-1 pr-3 text-right font-mono text-xs text-ink-muted">
                  {share.toFixed(1)}%
                </td>
                <td className="w-1/3 py-1">
                  {/* Scaled against the slowest stage, not the total: at 85% of
                      the run, generation would flatten every other bar to
                      invisibility and the cheap steps could not be compared. */}
                  <div className="h-1.5 w-full bg-page">
                    <div
                      className={dominant ? 'h-1.5 bg-registry' : 'h-1.5 bg-rule'}
                      style={{ width: `${slowest > 0 ? (ms / slowest) * 100 : 0}%` }}
                    />
                  </div>
                </td>
              </tr>
            )
          })}
        </tbody>
        <tfoot>
          <tr className="border-t border-rule">
            <td className="py-1 pr-3 text-xs text-ink-muted">
              measured across {timed.length} steps
            </td>
            <td className="py-1 pr-3 text-right font-mono text-xs text-ink">
              {formatMs(measured)}
            </td>
            <td colSpan={2} className="py-1 text-right text-xs text-ink-muted">
              end to end
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}
