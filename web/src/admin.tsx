import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider, createBrowserRouter } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import './index.css'
import { createQueryClient } from './lib/queryClient'
import { adminRoutes } from './routes/adminRoutes'

/** Separate entry point, reachable only by typing the URL. */
const queryClient = createQueryClient()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={createBrowserRouter(adminRoutes)} />
    </QueryClientProvider>
  </StrictMode>,
)
