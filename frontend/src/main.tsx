import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router'
import '@fontsource-variable/inter/wght.css'
import App from './App'
import './index.css'

const queryClient = new QueryClient({ defaultOptions: { queries: {
  staleTime: 90_000, gcTime: 10 * 60_000, retry: false, refetchOnWindowFocus: false,
} } })

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}><BrowserRouter><App /></BrowserRouter></QueryClientProvider>
  </StrictMode>,
)
