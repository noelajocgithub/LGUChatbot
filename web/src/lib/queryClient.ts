import { QueryClient } from '@tanstack/react-query'

/**
 * The query policy both entry points use.
 *
 * Shared so the two bundles cannot drift apart: retries would re-issue a failed
 * request the user already saw fail, and a refetch on window focus would
 * silently re-ask the model. Contains no reference to either surface, so it
 * stays clear of the user bundle purity rule (§5.7).
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  })
}
