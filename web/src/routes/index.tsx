import type { RouteObject } from 'react-router-dom'
import { ChatShell } from '../features/chat/ChatShell'

/**
 * The user route tree. It contains no path matching /admin, and the guard test
 * asserts that directly. The administrative routes live in a separate entry
 * point (`src/admin.tsx`) that this module never imports.
 */
export const userRoutes: RouteObject[] = [{ path: '/', element: <ChatShell /> }]
