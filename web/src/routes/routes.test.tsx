import { describe, expect, it } from 'vitest'
import { userRoutes } from './index'
import { adminRoutes } from './adminRoutes'

/**
 * §5.8 guard test: the user-facing route tree must contain no path matching
 * /admin. The in-source counterpart to the built-bundle purity check on the
 * Python side.
 */
describe('route tables', () => {
  function allPaths(routes: Array<{ path?: string; children?: unknown }>): string[] {
    return routes.flatMap((route) => [
      route.path ?? '',
      ...allPaths((route.children as typeof routes) ?? []),
    ])
  }

  it('the user route tree contains no admin path', () => {
    expect(allPaths(userRoutes).filter((p) => p.includes('admin'))).toEqual([])
  })

  it('the user route tree serves the chat surface at /', () => {
    expect(allPaths(userRoutes)).toContain('/')
  })

  it('the admin routes live in a separate table entirely', () => {
    expect(allPaths(adminRoutes).every((p) => p.startsWith('/admin'))).toBe(true)
  })

  it('the two tables share no path', () => {
    const user = new Set(allPaths(userRoutes))
    expect(allPaths(adminRoutes).some((p) => user.has(p))).toBe(false)
  })
})
