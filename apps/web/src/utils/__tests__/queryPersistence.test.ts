import { describe, expect, it, vi } from 'vitest'
import { QueryClient, type QueryStatus } from '@tanstack/react-query'
import type { ReactElement } from 'react'

function requete(cle: string, status: QueryStatus, data: unknown) {
  const client = new QueryClient()
  const query = client.getQueryCache().build(client, { queryKey: [cle], gcTime: Infinity })
  query.setState({ status, data })
  return query
}

// Le chemin variable reporte la résolution au test, même si le module manque.
const chemin = '@/utils/queryPersistence'
const charger = () => import(/* @vite-ignore */ chemin)

describe('Persistance des requêtes dans IndexedDB', () => {
  it.each([
    'announcements', 'user', 'admin-users', 'pdls', 'export-configs',
    'energy-providers', 'energy-offers', 'energy-providers-with-scrapers', 'sync-status',
  ])('exclut %s même après un succès', async (cle) => {
    const { shouldPersistQuery } = await charger()
    expect(shouldPersistQuery(requete(cle, 'success', { valeur: 1 }))).toBe(false)
  })

  it.each(['consumptionDetail', 'productionDetail'])('conserve %s si des données restent disponibles', async (cle) => {
    const { shouldPersistQuery } = await charger()
    expect(shouldPersistQuery(requete(cle, 'success', [42]))).toBe(true)
    expect(shouldPersistQuery(requete(cle, 'error', [42]))).toBe(true)
    expect(shouldPersistQuery(requete(cle, 'success', null))).toBe(false)
    expect(shouldPersistQuery(requete(cle, 'pending', undefined))).toBe(false)
  })

  it('réserve la persistance des autres requêtes aux succès', async () => {
    const { shouldPersistQuery } = await charger()
    expect(shouldPersistQuery(requete('tempo', 'success', []))).toBe(true)
    expect(shouldPersistQuery(requete('tempo', 'error', [42]))).toBe(false)
    expect(shouldPersistQuery(requete('tempo', 'pending', undefined))).toBe(false)
  })
})

const rendu = vi.hoisted(() => vi.fn())
vi.mock('react-dom/client', () => ({ default: { createRoot: () => ({ render: rendu }) } }))
vi.mock('@/App', () => ({ default: () => null }))
vi.mock('@tanstack/react-query-devtools', () => ({ ReactQueryDevtools: () => null }))

it('branche la règle de persistance sur le fournisseur de main.tsx', async () => {
  const regles = await charger()
  const filtre = vi.spyOn(regles, 'shouldPersistQuery')
  try {
    await import('@/main')
    let element: ReactElement = rendu.mock.calls[0][0]
    while (element && !element.props.persistOptions) element = element.props.children
    const appliquer = element.props.persistOptions.dehydrateOptions.shouldDehydrateQuery
    const annonces = requete('announcements', 'success', [])
    expect(appliquer(annonces)).toBe(false)
    expect(filtre).toHaveBeenCalledWith(annonces)
    expect(appliquer(requete('tempo', 'success', []))).toBe(true)
  } finally {
    filtre.mockRestore()
  }
})
