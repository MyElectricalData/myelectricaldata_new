import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { energyApi, type EnergyOffer } from '@/api/energy'
import { usePdlStore } from '@/stores/pdlStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import type { MeasureReading } from '@/types/api'
import type { YearlyCost } from '../types/euro.types'
import ConsumptionEuro from '../index'

const timestamp = '2026-12-24T12:00:00Z'
const pdl = '12345678901234'
const closed: EnergyOffer = {
  id: 'bleu-juillet', provider_id: 'p1', name: 'Tarif Bleu', offer_type: 'BASE', power_kva: 6,
  base_price: 0.1952, subscription_price: 15.47, is_active: false, valid_to: '2026-07-31T21:59:59Z',
}
const current = {
  ...closed, id: 'bleu-août', valid_to: undefined, valid_from: '2026-07-31T22:00:00Z',
  base_price: 0.2001, subscription_price: 15.86, is_active: true,
}
const market = { ...closed, id: 'marché-clos', name: 'Zen Fixe', base_price: 0.25, subscription_price: 12 }

vi.mock('@/api/energy', () => ({ energyApi: { getOffers: vi.fn(), getProviders: vi.fn() } }))
vi.mock('../components/EuroYearlyChart', () => ({ EuroYearlyChart: () => null }))
vi.mock('../components/EuroCostCards', () => ({
  EuroCostCards: ({ yearlyCosts }: { yearlyCosts: YearlyCost[] }) => (
    <output data-testid="coûts">{JSON.stringify(yearlyCosts)}</output>
  ),
}))
vi.mock('../components/OfferPricingCard', () => ({
  OfferPricingCard: (props: { selectedOffer: EnergyOffer; isRegulated?: boolean; isOfferClosed?: boolean }) => (
    <output data-testid="carte">{JSON.stringify({
      offre: props.selectedOffer.id, réglementée: !!props.isRegulated, close: !!props.isOfferClosed,
    })}</output>
  ),
}))
vi.mock('../components/EuroMonthlyBreakdown', () => ({
  EuroMonthlyBreakdown: ({ isRegulated }: { isRegulated?: boolean }) => (
    <output data-testid="détail">{isRegulated ? 'taux mensuels' : 'taux de l’offre'}</output>
  ),
}))

const originalPdl = usePdlStore.getState().selectedPdl
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(timestamp))
  usePdlStore.setState({ selectedPdl: pdl })
  vi.mocked(energyApi.getProviders).mockResolvedValue({ success: true, data: [{ id: 'p1', name: 'EDF' }], timestamp })
  vi.mocked(energyApi.getOffers).mockImplementation(async (_, history) => ({
    success: true, data: history ? [closed, current, market] : [current], timestamp,
  }))
})
afterEach(() => {
  vi.useRealTimers()
  usePdlStore.setState({ selectedPdl: originalPdl })
})

const summer = ['07', '08'].flatMap(month => Array.from({ length: 31 }, (_, i) => ({
  date: `2026-${month}-${String(i + 1).padStart(2, '0')}T12:00:00Z`, value: 10000,
})))

async function renderPage(selected: EnergyOffer, readings: MeasureReading[] = summer) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['user'], { email: 'client@example.org' })
  client.setQueryData(['pdls'], [{ id: 'p1', usage_point_id: pdl, selected_offer_id: selected.id }])
  client.setQueryData(['consumptionDetail', pdl], {
    success: true, timestamp, data: buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh' }),
  })
  render(<QueryClientProvider client={client}><ConsumptionEuro /></QueryClientProvider>)
  const costs = await screen.findByTestId('coûts', {}, { timeout: 4000 })
  expect(client.getMutationCache().getAll()).toHaveLength(0)
  expect(client.getQueryData(['pdls'])).toMatchObject([{ selected_offer_id: selected.id }])
  return (JSON.parse(costs.textContent!) as YearlyCost[])[0]
}

describe('Consommation Euros avec une offre de PDL close', () => {
  it('transmet les totaux des deux grilles au bilan', async () => {
    const year = await renderPage(closed)
    // 310 × 0,1952 + 15,47 = 75,982 puis 310 × 0,2001 + 15,86 = 77,891, soit 153,873 €.
    expect(year.months).toMatchObject([
      { month: '2026-07', totalCost: expect.closeTo(75.982, 8) },
      { month: '2026-08', totalCost: expect.closeTo(77.891, 8) },
    ])
    expect(year.totalCost).toBeCloseTo(153.873, 8)
  })
  it('présente la grille en vigueur dans la carte et les taxes mensuelles dans le détail', async () => {
    await renderPage(closed)
    expect(JSON.parse(screen.getByTestId('carte').textContent!)).toEqual({ offre: current.id, réglementée: true, close: false })
    expect(screen.getByTestId('détail')).toHaveTextContent('taux mensuels')
  })
  it('affiche l’avis pour un jour avec relevé antérieur à la première grille connue', async () => {
    vi.mocked(energyApi.getOffers).mockResolvedValue({
      success: true, timestamp, data: [{ ...closed, valid_from: '2026-07-02' }, current],
    })
    await renderPage(closed)
    expect(screen.getByText(/1 jour sans grille connue/i)).toBeVisible()
  })
  it('conserve les coûts, la carte close et la fiscalité de l’offre de marché', async () => {
    const year = await renderPage(market)
    // Chacun des deux mois coûte 310 × 0,25 + 12 = 89,50 €, soit 179 € en tout.
    expect(year.months.map(m => m.totalCost)).toEqual([89.5, 89.5])
    expect(year.totalCost).toBe(179)
    expect(JSON.parse(screen.getByTestId('carte').textContent!)).toEqual({ offre: market.id, réglementée: false, close: true })
    expect(screen.getByTestId('détail')).toHaveTextContent('taux de l’offre')
    expect(screen.queryByText(/sans grille connue/i)).not.toBeInTheDocument()
  })
})
