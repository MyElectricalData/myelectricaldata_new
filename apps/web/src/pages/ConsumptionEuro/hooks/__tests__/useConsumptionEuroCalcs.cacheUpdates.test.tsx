import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, it, expect } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'

// MED-181 : les relevés arrivent APRÈS le premier rendu (« Récupérer » lancé plus tard, récupération progressive
// par lots). Le calcul des coûts lisait le cache dans un useMemo qui ne dépendait d'aucune donnée du cache :
// il restait au `[]` calculé avant l'arrivée des relevés, et `hcHpCalculationTrigger` était ignoré.
// Chaque test simule ce que fait la page : écrire dans le cache, puis re-rendre le hook avec une version incrémentée.

const PDL = '12345678901234'
const KWH_PER_DAY = 10
const BASE_PRICE = 0.2 // €/kWh

const OFFER: EnergyOffer = {
  id: 'base-test',
  provider_id: 'test',
  name: 'Base test',
  offer_type: 'BASE',
  subscription_price: 12,
  base_price: BASE_PRICE,
  power_kva: 6,
  is_active: true,
}

// Jours calendaires consécutifs depuis `from` (YYYY-MM-DD), calculés en UTC pour ne pas dépendre du fuseau du test
const days = (from: string, count: number): string[] => {
  const [year, month, day] = from.split('-').map(Number)
  return Array.from({ length: count }, (_, i) => new Date(Date.UTC(year, month - 1, day + i)).toISOString().slice(0, 10))
}

// Un relevé par jour à midi, valeur en Wh
const response = (isoDays: string[]): APIResponse<EnedisMeasure> => ({
  success: true,
  data: buildMeasure(
    isoDays.map((isoDay) => ({ date: `${isoDay}T12:00:00`, value: KWH_PER_DAY * 1000 })),
    { grandeurMetier: 'CONS', unite: 'Wh' },
  ),
  timestamp: '2026-11-28T12:00:00Z',
})

function setup(initial?: APIResponse<EnedisMeasure>) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Relevés déjà en cache au premier rendu (page rouverte, données persistées)
  if (initial) queryClient.setQueryData(['consumptionDetail', PDL], initial)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const hook = renderHook(
    ({ version }: { version: number }) =>
      useConsumptionEuroCalcs({
        selectedPDL: PDL,
        selectedPDLDetails: undefined,
        selectedOffer: OFFER,
        hcHpCalculationTrigger: version,
      }),
    { wrapper, initialProps: { version: 0 } },
  )
  return { queryClient, hook }
}

describe('useConsumptionEuroCalcs : relevés arrivés après le premier rendu (MED-181)', () => {
  // Périodes de 365 jours = année glissante : la période d'analyse par défaut de la page
  const originalPreset = useDatePreferencesStore.getState().preset
  beforeEach(() => useDatePreferencesStore.setState({ preset: 'rolling' }))
  afterEach(() => useDatePreferencesStore.setState({ preset: originalPreset }))

  it('calcule les coûts quand les relevés arrivent dans un cache vide au premier rendu', () => {
    const { queryClient, hook } = setup()
    expect(hook.result.current.yearlyCosts).toEqual([])

    // Clé réelle de la récupération détaillée : ['consumptionDetail', pdl] (useUnifiedDataFetch, PageHeader)
    act(() => {
      queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 30)))
    })
    hook.rerender({ version: 1 })

    const [period] = hook.result.current.yearlyCosts
    expect(period).toBeDefined()
    expect(period.days).toBe(30)
    expect(period.totalKwh).toBeCloseTo(30 * KWH_PER_DAY, 6)
    expect(period.consumptionCost).toBeCloseTo(30 * KWH_PER_DAY * BASE_PRICE, 6)
  })

  it('recalcule à chaque lot : un 2e lot de relevés agrandit la période déjà calculée', () => {
    // 1er lot, déjà dans le cache au premier rendu du hook : témoin, ce cas marche avant le correctif
    const { queryClient, hook } = setup(response(days('2026-03-01', 10)))
    expect(hook.result.current.yearlyCosts[0]?.days).toBe(10)

    // 2e lot : la récupération progressive réécrit la même clé avec plus de jours
    act(() => {
      queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 25)))
    })
    hook.rerender({ version: 1 })

    const [period] = hook.result.current.yearlyCosts
    expect(period.days).toBe(25)
    expect(period.totalKwh).toBeCloseTo(25 * KWH_PER_DAY, 6)
  })

  it("prend aussi en compte une requête du même PDL sous une clé plus longue (['consumptionDetail', pdl, ...])", () => {
    const { queryClient, hook } = setup(response(days('2026-03-01', 10)))
    expect(hook.result.current.yearlyCosts[0]?.days).toBe(10)

    act(() => {
      queryClient.setQueryData(['consumptionDetail', PDL, 'lot-1'], response(days('2026-03-11', 10)))
    })
    hook.rerender({ version: 1 })

    const [period] = hook.result.current.yearlyCosts
    expect(period.days).toBe(20)
    expect(period.totalKwh).toBeCloseTo(20 * KWH_PER_DAY, 6)
  })
})
