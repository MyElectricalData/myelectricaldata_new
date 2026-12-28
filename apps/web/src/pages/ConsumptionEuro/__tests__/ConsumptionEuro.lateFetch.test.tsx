import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure, PDL } from '@/types/api'
import type { SelectedOfferWithProvider, YearlyCost } from '../types/euro.types'
import { buildMeasure } from '@/utils/enedisMeasure'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import ConsumptionEuro from '../index'

// MED-181 : la page arrêtait de sonder le cache 5 s après son ouverture (10 x 500 ms). Un « Récupérer » lancé
// plus tard (ici à +6 s) n'affichait rien avant un changement de page. On simule la page ouverte sans relevés,
// puis la récupération qui écrit la clé réelle ['consumptionDetail', pdl] dans le cache.

const PDL = '12345678901234'

const OFFER: SelectedOfferWithProvider = {
  id: 'base-test',
  provider_id: 'test',
  providerName: 'Test',
  name: 'Base test',
  offer_type: 'BASE',
  subscription_price: 12,
  base_price: 0.2,
  power_kva: 6,
  is_active: true,
}

const PDL_DETAILS = { id: 'pdl-id', usage_point_id: PDL, selected_offer_id: OFFER.id } as unknown as PDL

// Dépendances réseau et stores de compte : hors sujet, la page lit le cache React Query comme en production
vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: [PDL_DETAILS] }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('../hooks/useEuroOffers', () => ({
  useEuroOffers: () => ({
    providers: [],
    isLoadingOffers: false,
    selectedOfferWithProvider: OFFER,
    comparisonOfferWithProvider: null,
    compatibleOffers: [],
    isSelectedOfferClosed: false,
    regulatedGrids: [],
    offerInForce: null,
  }),
}))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

// Sous-composants graphiques : seul ce que la page leur passe compte (les coûts calculés)
vi.mock('../components/EuroCostCards', () => ({
  EuroCostCards: ({ yearlyCosts }: { yearlyCosts: YearlyCost[] }) => (
    <div data-testid="cost-cards">{yearlyCosts.length} période(s), {yearlyCosts[0]?.totalKwh ?? 0} kWh</div>
  ),
}))
vi.mock('../components/EuroYearlyChart', () => ({ EuroYearlyChart: () => <div data-testid="yearly-chart" /> }))
vi.mock('../components/EuroMonthlyBreakdown', () => ({ EuroMonthlyBreakdown: () => <div data-testid="monthly-breakdown" /> }))
vi.mock('../components/OfferPricingCard', () => ({ OfferPricingCard: () => <div data-testid="offer-card" /> }))
vi.mock('../components/InfoBlock', () => ({ InfoBlock: () => <div data-testid="info-block" /> }))
vi.mock('@/components/OfferSelector', () => ({ default: () => <div data-testid="offer-selector" /> }))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: ({ children }: { children: ReactNode }) => <div>{children}</div> }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => <div data-testid="loading-placeholder" /> }))

const days = (from: string, count: number): string[] => {
  const [year, month, day] = from.split('-').map(Number)
  return Array.from({ length: count }, (_, i) => new Date(Date.UTC(year, month - 1, day + i)).toISOString().slice(0, 10))
}

const response = (isoDays: string[]): APIResponse<EnedisMeasure> => ({
  success: true,
  data: buildMeasure(
    isoDays.map((isoDay) => ({ date: `${isoDay}T12:00:00`, value: 10_000 })),
    { grandeurMetier: 'CONS', unite: 'Wh' },
  ),
  timestamp: '2026-11-28T12:00:00Z',
})

const EMPTY_STATE = /Aucune donnée de consommation/

function renderPage(queryClient: QueryClient) {
  return render(
    <QueryClientProvider client={queryClient}>
      <ConsumptionEuro />
    </QueryClientProvider>,
  )
}

// Fait avancer les faux timers (sondage, fin d'initialisation, fondu d'entrée) dans act()
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

describe('ConsumptionEuro : récupération lancée après l\'ouverture de la page (MED-181)', () => {
  const originalPdl = usePdlStore.getState().selectedPdl
  const originalPreset = useDatePreferencesStore.getState().preset
  let queryClient: QueryClient

  beforeEach(() => {
    vi.useFakeTimers()
    usePdlStore.setState({ selectedPdl: PDL })
    useDatePreferencesStore.setState({ preset: 'rolling' })
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  })
  afterEach(() => {
    vi.useRealTimers()
    usePdlStore.setState({ selectedPdl: originalPdl })
    useDatePreferencesStore.setState({ preset: originalPreset })
  })

  it('témoin : des relevés déjà en cache à l\'ouverture donnent les coûts', async () => {
    queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 30)))
    renderPage(queryClient)
    await advance(2000)

    expect(screen.queryByText(EMPTY_STATE)).not.toBeInTheDocument()
    expect(screen.getByTestId('cost-cards')).toHaveTextContent('1 période(s), 300 kWh')
  })

  it('témoin : sans relevés, la page invite à récupérer', async () => {
    renderPage(queryClient)
    await advance(6000)

    expect(screen.getByText(EMPTY_STATE)).toBeInTheDocument()
    expect(screen.queryByTestId('cost-cards')).not.toBeInTheDocument()
  })

  it('des relevés écrits 6 s après l\'ouverture (sondage de 5 s terminé) affichent les coûts', async () => {
    renderPage(queryClient)
    await advance(6000)
    expect(screen.getByText(EMPTY_STATE)).toBeInTheDocument()

    await act(async () => {
      queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 30)))
    })
    // Fondu d'entrée depuis le cache (500 ms puis 300 ms) puis rendu des sections
    await advance(2000)

    expect(screen.queryByText(EMPTY_STATE)).not.toBeInTheDocument()
    expect(screen.getByTestId('cost-cards')).toHaveTextContent('1 période(s), 300 kWh')
    expect(screen.getByTestId('yearly-chart')).toBeInTheDocument()
    expect(screen.getByTestId('monthly-breakdown')).toBeInTheDocument()
  })

  it('un 2e lot de la récupération progressive met à jour les coûts affichés', async () => {
    renderPage(queryClient)
    await advance(6000)

    await act(async () => {
      queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 10)))
    })
    await advance(2000)
    expect(screen.getByTestId('cost-cards')).toHaveTextContent('1 période(s), 100 kWh')

    await act(async () => {
      queryClient.setQueryData(['consumptionDetail', PDL], response(days('2026-03-01', 25)))
    })
    await advance(2000)

    expect(screen.getByTestId('cost-cards')).toHaveTextContent('1 période(s), 250 kWh')
  })
})
