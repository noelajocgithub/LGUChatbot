import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import './index.css'
import { ChatShell } from './features/chat/ChatShell'

/**
 * The user entry point.
 *
 * This module — and everything reachable from it — must contain no reference to
 * the administrative surface: no link, no route hint, no conditional render,
 * not even the string (§1, §2.7). The admin UI is a *separate HTML entry point*
 * rather than a lazy chunk, because a lazy import leaves both the chunk path
 * and a `modulepreload` hint in the user's HTML, which would let a browser
 * prefetch the admin bundle for every visitor.
 *
 * `test_user_bundle_purity` greps the built entry chunk to keep this honest.
 */
const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ChatShell />
    </QueryClientProvider>
  </StrictMode>,
)
