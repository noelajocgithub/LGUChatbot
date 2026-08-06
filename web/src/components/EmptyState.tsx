/** Empty screens invite action (§10). Quiet text, no illustration. */
export interface EmptyStateProps {
  title: string
  body: string
  children?: React.ReactNode
}

export function EmptyState({ title, body, children }: EmptyStateProps) {
  return (
    <div data-testid="empty-state" className="mx-auto max-w-chat py-16 text-center">
      <h2 className="font-display text-lg text-ink">{title}</h2>
      <p className="mt-2 text-base text-ink-muted">{body}</p>
      {children ? <div className="mt-6">{children}</div> : null}
    </div>
  )
}
