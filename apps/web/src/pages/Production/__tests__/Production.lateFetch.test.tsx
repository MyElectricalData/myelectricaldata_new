import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure, PDL } from '@/types/api'
import { buildMeasure, getReadings } from '@/utils/enedisMeasure'
import { resolveProductionPdl } from '@/utils/productionPdl'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import Production from '../index'

// MED-185 : la page Production arrête de sonder le cache après 10 s (20 x 500 ms). Un « Récupérer » lancé plus
// tard (ici à +12 s) actualise-t-il l'écran ? On simule la page ouverte sans relevés, puis la récupération qui
// écrit les clés réelles de useUnifiedDataFetch : ['productionDaily', pdl] puis ['productionDetail', pdl].
// Le PDL de la clé est celui que useUnifiedDataFetch résout : le PDL sélectionné s'il a la production, sinon le
// PDL de production lié.

const PROD = '99999999999991'
const CONSO = '12345678901234'

const pdl = (fields: Partial<PDL>) => ({ is_active: true, ...fields }) as unknown as PDL

const PROD_ONLY = pdl({ id: 'uuid-prod', usage_point_id: PROD, has_production: true, has_consumption: false })
const CONSO_LINKED = pdl({
  id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: false, linked_production_pdl_id: 'uuid-prod',
})
const CONSO_PROD_LINKED = pdl({
  id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true, linked_production_pdl_id: 'uuid-prod',
})

// Les PDL servis à la page, modifiables par scénario
const pdlState = vi.hoisted(() => ({ pdls: [] as unknown[] }))

// Dépendances réseau et stores de compte : hors sujet, la page lit le cache React Query comme en production
vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: pdlState.pdls }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/api/enedis', () => ({ enedisApi: { getProductionDaily: vi.fn(), getProductionDetailBatch: vi.fn() } }))
vi.mock('@/api/sync', () => ({ syncApi: { getStatusPdl: vi.fn(() => Promise.resolve(null)) } }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), loading: vi.fn(), dismiss: vi.fn() } }))

// Sous-composants graphiques : seul ce que la page leur passe compte (relevés quotidiens, jours détaillés)
vi.mock('../components/YearlyProductionCards', () => ({
  YearlyProductionCards: ({ productionData }: { productionData: unknown }) => (
    <div data-testid="production-cards">{getReadings(productionData).length} relevé(s) quotidien(s)</div>
  ),
}))
vi.mock('../components/YearlyProduction', () => ({ YearlyProduction: () => <div data-testid="yearly-production" /> }))
vi.mock('../components/AnnualProductionCurve', () => ({ AnnualProductionCurve: () => <div data-testid="annual-curve" /> }))
vi.mock('@/components/DetailedCurve', () => ({
  DetailedCurve: ({ detailByDayData, selectedPDL }: { detailByDayData: unknown[]; selectedPDL: string | null }) => (
    <div data-testid="detailed-curve">{detailByDayData.length} jour(s) détaillé(s), PDL {selectedPDL}</div>
  ),
}))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: ({ children }: { children: ReactNode }) => <div>{children}</div> }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => <div data-testid="loading-placeholder" /> }))

const days = (from: string, count: number): string[] => {
  const [year, month, day] = from.split('-').map(Number)
  return Array.from({ length: count }, (_, i) => new Date(Date.UTC(year, month - 1, day + i)).toISOString().slice(0, 10))
}

const dailyResponse = (): APIResponse<EnedisMeasure> => ({
  success: true,
  data: buildMeasure(
    days('2026-03-01', 30).map((isoDay) => ({ date: `${isoDay}T12:00:00`, value: 10_000 })),
    { grandeurMetier: 'PROD', unite: 'Wh' },
  ),
  timestamp: '2026-11-28T12:00:00Z',
})

// 3 jours de courbe de charge à 30 min : detailByDayData ne garde que les jours de 40 points au moins
const detailResponse = (): APIResponse<EnedisMeasure> => ({
  success: true,
  data: buildMeasure(
    days('2026-11-20', 3).flatMap((isoDay) =>
      Array.from({ length: 48 }, (_, i) => ({
        date: `${isoDay}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`,
        value: 500,
      })),
    ),
    { grandeurMetier: 'PROD', unite: 'W' },
  ),
  timestamp: '2026-11-28T12:00:00Z',
})

const EMPTY_STATE = /Aucune donnée de production/

function renderPage(queryClient: QueryClient) {
  return render(
    <QueryClientProvider client={queryClient}>
      <Production />
    </QueryClientProvider>,
  )
}

// Fait avancer les faux timers (sondage, fin d'initialisation, fondu d'entrée) par pas de 250 ms, un act() par pas :
// React ne rend, et donc ne programme les minuteries suivantes (fondu de 500 puis 300 ms), qu'à la sortie d'act()
const advance = async (ms: number) => {
  for (let elapsed = 0; elapsed < ms; elapsed += 250) {
    await act(async () => { await vi.advanceTimersByTimeAsync(250) })
  }
}

// Écrit le cache comme le fait une récupération (useUnifiedDataFetch) : quotidien puis détail. Un quotidien refusé
// (daily null) n'écrit rien : handleDaily s'arrête sur setStatus('error'), le détail est écrit quand même.
const writeCache = async (queryClient: QueryClient, pdlKey: string, daily: APIResponse<EnedisMeasure> | null) => {
  await act(async () => {
    if (daily) queryClient.setQueryData(['productionDaily', pdlKey], daily)
    queryClient.setQueryData(['productionDetail', pdlKey], detailResponse())
  })
}

const expectDataDisplayed = () => {
  expect(screen.queryByText(EMPTY_STATE)).not.toBeInTheDocument()
  expect(screen.getByTestId('detailed-curve')).toHaveTextContent('3 jour(s) détaillé(s)')
}

const SCENARIOS = [
  { name: 'PDL de production seul', pdls: [PROD_ONLY], selected: PROD, cacheKey: PROD },
  { name: 'PDL de consommation lié à une production (sans production propre)', pdls: [CONSO_LINKED, PROD_ONLY], selected: CONSO, cacheKey: PROD },
]

describe('Production : récupération lancée après l\'ouverture de la page (MED-185)', () => {
  const originalPdl = usePdlStore.getState().selectedPdl
  const originalPreset = useDatePreferencesStore.getState().preset
  let queryClient: QueryClient

  beforeEach(() => {
    vi.useFakeTimers()
    useDatePreferencesStore.setState({ preset: 'rolling' })
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  })
  afterEach(() => {
    vi.useRealTimers()
    usePdlStore.setState({ selectedPdl: originalPdl })
    useDatePreferencesStore.setState({ preset: originalPreset })
  })

  const open = (scenario: { pdls: PDL[]; selected: string }) => {
    pdlState.pdls = scenario.pdls
    usePdlStore.setState({ selectedPdl: scenario.selected })
    return renderPage(queryClient)
  }

  describe.each(SCENARIOS)('$name', (scenario) => {
    it('témoin : des relevés déjà en cache à l\'ouverture sont affichés', async () => {
      queryClient.setQueryData(['productionDaily', scenario.cacheKey], dailyResponse())
      queryClient.setQueryData(['productionDetail', scenario.cacheKey], detailResponse())
      open(scenario)
      await advance(2000)

      expectDataDisplayed()
      expect(screen.getByTestId('production-cards')).toHaveTextContent('30 relevé(s) quotidien(s)')
    })

    it('témoin : une récupération 3 s après l\'ouverture (sondage en cours) est affichée', async () => {
      open(scenario)
      await advance(3000)
      expect(screen.getByText(EMPTY_STATE)).toBeInTheDocument()

      await writeCache(queryClient, scenario.cacheKey, dailyResponse())
      await advance(2000)

      expectDataDisplayed()
      expect(screen.getByTestId('production-cards')).toHaveTextContent('30 relevé(s) quotidien(s)')
    })

    it('une récupération 12 s après l\'ouverture (sondage de 10 s terminé) est affichée', async () => {
      open(scenario)
      await advance(12_000)
      expect(screen.getByText(EMPTY_STATE)).toBeInTheDocument()

      await writeCache(queryClient, scenario.cacheKey, dailyResponse())
      await advance(2000)

      expectDataDisplayed()
      expect(screen.getByTestId('production-cards')).toHaveTextContent('30 relevé(s) quotidien(s)')
    })

    it('quotidien refusé, courbe de charge récupérée 12 s après l\'ouverture : la courbe est affichée', async () => {
      open(scenario)
      await advance(12_000)

      await writeCache(queryClient, scenario.cacheKey, null)
      await advance(2000)

      expectDataDisplayed()
    })

    it('quotidien refusé, courbe de charge récupérée 3 s après l\'ouverture : la courbe est affichée', async () => {
      open(scenario)
      await advance(3000)

      await writeCache(queryClient, scenario.cacheKey, null)
      await advance(2000)

      expectDataDisplayed()
    })
  })

  // Revue MED-185 : l'abonnement lit par préfixe, une entrée ['productionDetail', pdl, <suffixe>] (cache persisté
  // d'une ancienne version) ne doit pas masquer la clé exacte écrite par la récupération. Avant MED-185 la page
  // ne lisait que la clé exacte.
  it('une entrée de cache à clé suffixée ne masque pas la clé exacte récupérée plus tard', async () => {
    const oneDay: APIResponse<EnedisMeasure> = {
      ...detailResponse(),
      data: buildMeasure(
        getReadings(detailResponse().data).slice(0, 48),
        { grandeurMetier: 'PROD', unite: 'W' },
      ),
    }
    queryClient.setQueryData(['productionDetail', PROD, '2026-11-20'], oneDay)
    open({ pdls: [PROD_ONLY], selected: PROD })
    await advance(12_000)

    await writeCache(queryClient, PROD, dailyResponse())
    await advance(2000)

    expectDataDisplayed()
  })

  // PDL à la fois consommation et production, lié à un PDL de production : avant MED-185, la page lisait le PDL
  // lié alors que useUnifiedDataFetch écrivait sous le PDL sélectionné. Les deux passent désormais par
  // resolveProductionPdl (lien d'abord) ; l'écrivain est prouvé par useUnifiedDataFetch.productionPdl.test.tsx.
  describe('PDL de consommation avec production propre ET lien vers un PDL de production', () => {
    const scenario = { pdls: [CONSO_PROD_LINKED, PROD_ONLY], selected: CONSO }

    it('témoin : relevés écrits sous le PDL de production lié, 3 s après l\'ouverture', async () => {
      open(scenario)
      await advance(3000)

      await writeCache(queryClient, PROD, dailyResponse())
      await advance(2000)

      expectDataDisplayed()
    })

    it('relevés écrits sous la clé résolue par useUnifiedDataFetch, 12 s après l\'ouverture', async () => {
      const writerKey = resolveProductionPdl(CONSO_PROD_LINKED, scenario.pdls)
      expect(writerKey).toBe(PROD)
      open(scenario)
      await advance(12_000)

      await writeCache(queryClient, writerKey as string, dailyResponse())
      await advance(2000)

      expectDataDisplayed()
    })
  })
})
