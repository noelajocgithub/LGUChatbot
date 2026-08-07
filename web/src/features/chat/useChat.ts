import { useCallback, useState } from 'react'
import { ApiError, api, type ChatAnswer, type ChatStep, type IndexingDetail } from '../../lib/api'

export interface Turn {
  question: string
  answer: ChatAnswer | null
  error: string | null
}

/**
 * Chat state. The 409 is handled as a *state*, not an error: §2.6 calls it a
 * real product state, and rendering it as a failure would misrepresent a system
 * that is working exactly as designed.
 */
export interface Progress {
  /** Every step, announced before any work starts, so the UI can show the
   *  whole list greyed rather than growing it one item at a time. */
  steps: ChatStep[]
  /** Stage names already finished. */
  done: string[]
}

export function useChat() {
  const [turns, setTurns] = useState<Turn[]>([])
  const [pending, setPending] = useState(false)
  const [indexing, setIndexing] = useState<IndexingDetail | null>(null)
  const [progress, setProgress] = useState<Progress>({ steps: [], done: [] })

  const ask = useCallback(
    async (question: string) => {
      const trimmed = question.trim()
      if (!trimmed || pending) return

      setPending(true)
      setIndexing(null)
      setProgress({ steps: [], done: [] })
      try {
        const answer = await api.chatStream(trimmed, {
          onStart: (steps) => setProgress({ steps, done: [] }),
          onStage: (step) =>
            setProgress((previous) => ({
              ...previous,
              done: previous.done.includes(step.stage)
                ? previous.done
                : [...previous.done, step.stage],
            })),
        })
        setTurns((previous) => [...previous, { question: trimmed, answer, error: null }])
      } catch (caught) {
        if (caught instanceof ApiError && caught.isIndexing) {
          setIndexing(caught.indexing ?? { detail: caught.message, filename: null, progress: null })
          return
        }
        const message =
          caught instanceof ApiError
            ? caught.message
            : 'The assistant is unavailable. Check that the API is running.'
        setTurns((previous) => [...previous, { question: trimmed, answer: null, error: message }])
      } finally {
        setPending(false)
      }
    },
    [pending],
  )

  return { turns, pending, indexing, progress, ask }
}
