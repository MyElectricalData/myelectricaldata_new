import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { EuroMonthlyBreakdown } from '../../components/EuroMonthlyBreakdown'
import { EuroCostCards } from '../../components/EuroCostCards'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL_ID = '12345678901234'
const TS = '2026-01-19T12:00:00Z'
const ejp = {
  id: 'ejp', provider_id: 'edf', name: 'Tarif Bleu - EJP', offer_type: 'EJP', subscription_price: 31, power_kva: 9, is_active: true,
  ejp_normal: '0.2', ejp_peak: '1.5',
} as unknown as EnergyOffer
const base = { ...ejp, id: 'base', name: 'Base', offer_type: 'BASE', base_price: 0.25 } as EnergyOffer
// Pointe le 15/01 ; 17/01 absent, le 18 dépend de lui de 0 h à 1 h
const calendar = [
  { date: '2026-01-13', is_peak: false }, { date: '2026-01-14', is_peak: false }, { date: '2026-01-15', is_peak: true },
  { date: '2026-01-16', is_peak: false }, { date: '2026-01-18', is_peak: false },
]
// 1 kWh par heure
const readings = [14, 15, 16, 17, 18].flatMap(day => Array.from({ length: 48 }, (_, i) => ({
  date: `2026-01-${day}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`, value: 500,
})))
// Les heures creuses du compteur ne doivent jamais servir pour une offre EJP
const details = { pricing_option: 'EJP', offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL

function renderCalcs(selectedOffer: EnergyOffer) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['consumptionDetail', PDL_ID, 'lot'], {
    success: true, data: buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' }), timestamp: TS,
  })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionEuroCalcs({ selectedPDL: PDL_ID, selectedPDLDetails: details, selectedOffer, hcHpCalculationTrigger: 0 }), { wrapper }).result
}

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset().mockImplementation(async path => {
    if (path !== 'ejp/days') throw new Error(`Chemin inattendu : ${path}`)
    return { success: true, data: calendar, timestamp: TS }
  })
})
afterEach(cleanup)

describe('useConsumptionEuroCalcs : offre EJP (issue #299)', () => {
  it('applique le prix de pointe de 7 h à 1 h les vrais jours EJP, jours inconnus exclus', async () => {
    const result = renderCalcs(ejp)
    await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
    const year = result.current.yearlyCosts[0]
    // 14/01 : 24 ; 15/01 : 7 + 17 ; 16/01 : 23 + 1
    expect(year.hcKwh).toBeCloseTo(54, 6)
    expect(year.hpKwh).toBeCloseTo(18, 6)
    expect(year.hcCost).toBeCloseTo(54 * 0.2, 6)
    expect(year.hpCost).toBeCloseTo(18 * 1.5, 6)
    expect(year.totalKwh).toBeCloseTo(72, 6)
    // Ni kWh, ni euros, ni jours couverts, donc pas d'abonnement, pour les jours inconnus
    expect(year.days).toBe(3)
    expect(year.subscriptionCost).toBeCloseTo(3, 6)
    expect(year.ejpUnknownDays).toEqual({ count: 2, firstDay: '2026-01-17', lastDay: '2026-01-18' })

    const { container } = render(<EuroCostCards yearlyCosts={result.current.yearlyCosts} selectedOffer={ejp} isLoading={false} />)
    expect(container.textContent).toContain('75% normales')
    expect(container.textContent).toContain('Heures de pointe')
    expect(container.textContent).not.toMatch(/Creuses|Pleines|HC/)
    const monthly = render(<EuroMonthlyBreakdown yearlyCosts={result.current.yearlyCosts} selectedOffer={ejp} isDarkMode={false} />)
    expect(monthly.container.textContent).toContain('Pointe kWh')
    expect(monthly.container.textContent).not.toMatch(/Creuses|Pleines|HC|HP/)
  })

  it('ne calcule rien avant l’arrivée du calendrier', () => {
    vi.mocked(apiClient.get).mockImplementation(() => new Promise(() => {}))
    expect(renderCalcs(ejp).current.yearlyCosts).toEqual([])
  })

  it('garde la période et signale tous ses jours quand le calendrier est en échec', async () => {
    vi.mocked(apiClient.get).mockRejectedValue(new Error('panne'))
    const result = renderCalcs(ejp)
    await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
    expect(result.current.yearlyCosts[0]).toMatchObject({ totalKwh: 0, totalCost: 0, days: 0, ejpUnknownDays: { count: 5 } })
  })

  it('n’exclut aucun jour pour une offre Base, même sur un compteur en EJP', () => {
    const year = renderCalcs(base).current.yearlyCosts[0]
    expect(year.totalKwh).toBeCloseTo(120, 6)
    expect(year.consumptionCost).toBeCloseTo(30, 6)
    expect(year.ejpUnknownDays).toBeUndefined()
    expect(apiClient.get).not.toHaveBeenCalled()
  })
})
