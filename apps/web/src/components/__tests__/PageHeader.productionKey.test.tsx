// MED-198 : prouve que PageHeader détecte les lectures sous la clé de production du résolveur partagé.
import { describe, it, expect, vi } from 'vitest'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { PDL } from '@/types/api'
import { resolveProductionPdl } from '@/utils/productionPdl'
import PageHeader from '../PageHeader'

const state = vi.hoisted(() => ({ selected: '', hasCachedData: null as null | (() => boolean) }))
vi.mock('@/stores/pdlStore', () => ({ usePdlStore: () => ({ selectedPdl: state.selected, setSelectedPdl: vi.fn(), impersonation: null, clearImpersonation: vi.fn() }) }))
vi.mock('@/stores/dataFetchStore', () => ({ useDataFetchStore: () => ({ setFetchDataFunction: vi.fn(), isLoading: false, setIsLoading: vi.fn() }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isAdmin: () => false }) }))
vi.mock('@/hooks/useAppMode', () => ({ useAppMode: () => ({ isServerMode: false }) }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/hooks/useClientAutoRefresh', () => ({ useClientAutoRefresh: (args: { hasCachedData: () => boolean }) => { state.hasCachedData = args.hasCachedData } }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi: { getAllSharedPdls: vi.fn() } }))
const PROD = '99999999999991'
const CONSO = '12345678901234'
const pdl = (fields: Partial<PDL>) => ({ is_active: true, ...fields }) as unknown as PDL
const PROD_ONLY = pdl({ id: 'uuid-prod', usage_point_id: PROD, has_production: true, has_consumption: false })
const CONSO_LINKED = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: false, linked_production_pdl_id: 'uuid-prod' })
const CONSO_PROD_LINKED = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true, linked_production_pdl_id: 'uuid-prod' })
const CONSO_PROD = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true })
const cases = [
  ['consommation liée', CONSO_LINKED],
  ['consommation et production liées', CONSO_PROD_LINKED],
  ['production propre', CONSO_PROD],
  ['production seule', PROD_ONLY],
] as const
const allFor = (selected: PDL) => selected.id === PROD_ONLY.id ? [PROD_ONLY] : [PROD_ONLY, selected]

// Une réponse contenant des lectures, au format utilisé par le test MED-185.
const measure = () => ({ success: true, data: { meter_reading: {
  usage_point_id: PROD, start: '2026-11-29', end: '2026-12-01',
  reading_type: { unit: 'W', measurement_kind: 'PROD' },
  interval_reading: [{ value: '100', date: '2026-11-29 12:00:00', interval_length: 'PT30M' }],
} } })

describe('clé de production de PageHeader', () => {
  it.each(cases)('%s', (_label, selected) => {
    const all = allFor(selected)
    const expected = resolveProductionPdl(selected, all) ?? selected.usage_point_id
    state.selected = selected.usage_point_id
    state.hasCachedData = null
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['pdls'], all)
    client.setQueryData(['productionDaily', expected], measure())
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/production']}><PageHeader /></MemoryRouter></QueryClientProvider>)
    expect(state.hasCachedData).not.toBeNull()
    expect(state.hasCachedData!()).toBe(true)
    const other = all.find(p => p.usage_point_id !== expected)?.usage_point_id
    if (other) {
      client.removeQueries({ queryKey: ['productionDaily', expected], exact: true })
      client.setQueryData(['productionDaily', other], measure())
      expect(state.hasCachedData!()).toBe(false)
    }
  })
})
