import type { RouteObject } from 'react-router-dom'
import { AdminLogin } from '../features/admin/AdminLogin'
import { AdminShell } from '../features/admin/AdminShell'

/**
 * Admin route table, in its own module so Rollup can place it — and everything
 * it imports — in a separate chunk. The user entry chunk must contain none of
 * this (§5.7 user bundle purity).
 */
export const adminRoutes: RouteObject[] = [
  { path: '/admin', element: <AdminShell /> },
  { path: '/admin/login', element: <AdminLogin /> },
]

export default adminRoutes
