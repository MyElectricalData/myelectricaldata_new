import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient } from '@tanstack/react-query'
import { ReactQueryDevtools } from '@tanstack/react-query-devtools'
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client'
import { HelmetProvider } from 'react-helmet-async'
import { get, set, del } from 'idb-keyval'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import { shouldPersistQuery } from '@/utils/queryPersistence'
import './index.css'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
      gcTime: 1000 * 60 * 60 * 24, // 24 hours - keep data in cache for one day
      staleTime: 1000 * 60 * 60 * 24, // 24 hours - consider data fresh for one day
    },
  },
})

// Create persister for IndexedDB to persist React Query cache across page reloads
// Using IndexedDB instead of localStorage to handle large data (detail queries ~3MB each)
// IndexedDB has much higher limits (~50MB-1GB) compared to localStorage (~5-10MB)
const persister = {
  persistClient: async (client: any) => {
    await set('myelectricaldata-query-cache', client)
  },
  restoreClient: async () => {
    return await get('myelectricaldata-query-cache')
  },
  removeClient: async () => {
    await del('myelectricaldata-query-cache')
  },
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <HelmetProvider>
    <PersistQueryClientProvider
      client={queryClient}
      persistOptions={{
        persister,
        maxAge: 1000 * 60 * 60 * 24 * 7, // 7 days - keep persisted data for one week
        // Version du format des réponses : la changer jette le cache persisté (passage Enedis Data Connect 2026)
        buster: 'enedis-2026',
        dehydrateOptions: {
          // Aucune saisie en attente n'est gardée : restaurée sans sa fonction d'envoi, elle resterait en tête de
          // la file de son PDL (useContractSave) et bloquerait tous les enregistrements suivants (MED-294)
          shouldDehydrateMutation: () => false,
          shouldDehydrateQuery: (query) => shouldPersistQuery(query),
        }
      }}
    >
      <BrowserRouter
        future={{
          v7_startTransition: true,
          v7_relativeSplatPath: true
        }}
      >
        <App />
      </BrowserRouter>
      <ReactQueryDevtools initialIsOpen={false} />
    </PersistQueryClientProvider>
    </HelmetProvider>
  </React.StrictMode>
)
