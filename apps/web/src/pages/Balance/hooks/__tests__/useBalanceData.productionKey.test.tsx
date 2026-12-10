// MED-198 : prouve que le Bilan lit la clé de production définie par le résolveur partagé.
import { describe, it, expect, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { PDL } from '@/types/api'
import { resolveProductionPdl } from '@/utils/productionPdl'
import { useBalanceData } from '../useBalanceData'

vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: state.pdls }) }))
const state = vi.hoisted(() => ({ pdls: [] as PDL[] }))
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

describe('clé de production du Bilan', () => {
  it.each(cases)('%s', (_label, selected) => {
    const all = allFor(selected)
    state.pdls = all
    const expected = resolveProductionPdl(selected, all) ?? selected.usage_point_id
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useBalanceData(selected.usage_point_id, null), { wrapper })
    expect(result.current.productionPDL).toBe(expected)
    expect(client.getQueryCache().findAll({ queryKey: ['productionDaily', expected], exact: true })).toHaveLength(1)
  })
})
