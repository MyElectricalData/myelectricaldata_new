import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'

const listConfigs = vi.fn()

vi.mock('../export', () => ({
  exportApi: { listConfigs: (...args: unknown[]) => listConfigs(...args) },
}))

import { exportConfigsQueryKey, exportConfigsQueryOptions } from '../exportQueries'

const CACHED = { success: true, data: { configs: [] } }
const SERVER = { success: true, data: { configs: [{ id: 'cfg-1', export_type: 'mqtt' }] } }

/** Même réglage global que `main.tsx` : données fraîches pendant 24 h. */
function makeClient() {
  return new QueryClient({
    defaultOptions: { queries: { staleTime: 1000 * 60 * 60 * 24, retry: false } },
  })
}

function wrapperFor(client: QueryClient) {
  return ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

describe('exportConfigsQueryOptions (MED-124, suite de #213)', () => {
  beforeEach(() => {
    listConfigs.mockReset()
    listConfigs.mockResolvedValue(SERVER)
  })

  it('porte la clé unique attendue par main.tsx et les invalidations des pages', () => {
    expect(exportConfigsQueryKey).toEqual(['export-configs'])
    expect(exportConfigsQueryOptions().queryKey).toEqual(['export-configs'])
  })

  it('relit toujours la configuration (staleTime 0), même avec le staleTime global de 24 h', () => {
    expect(exportConfigsQueryOptions().staleTime).toBe(0)
  })

  it('relit le serveur au montage alors que le cache est déjà frais', async () => {
    const client = makeClient()
    client.setQueryData(exportConfigsQueryKey, CACHED)

    const { result } = renderHook(() => useQuery(exportConfigsQueryOptions()), {
      wrapper: wrapperFor(client),
    })

    await waitFor(() => expect(listConfigs).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(result.current.data).toEqual(SERVER))
  })

  it('témoin : sans staleTime 0, le même cache frais ne serait pas relu', async () => {
    const client = makeClient()
    client.setQueryData(exportConfigsQueryKey, CACHED)

    // On retire la clé (un `staleTime: undefined` explicite écraserait le défaut global au lieu de l'hériter).
    const { staleTime: _removed, ...withoutStaleTime } = exportConfigsQueryOptions()
    const { result } = renderHook(() => useQuery(withoutStaleTime), {
      wrapper: wrapperFor(client),
    })

    await waitFor(() => expect(result.current.data).toEqual(CACHED))
    expect(listConfigs).not.toHaveBeenCalled()
  })
})
