import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure, MeasureReading, PDL } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL_ID = '12345678901234'
const TS = '2026-12-21T12:00:00Z'
const pdlDetails = { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL
const tempoOffer: EnergyOffer = {
  id: 'tempo', provider_id: 'p', name: 'Tempo', offer_type: 'TEMPO', subscription_price: 30,
  tempo_blue_hc: 0.1, tempo_blue_hp: 0.2,
  tempo_white_hc: 0.3, tempo_white_hp: 0.4,
  tempo_red_hc: 1, tempo_red_hp: 2,
}

function daysBetween(start: string, end: string): string[] {
  const days: string[] = []
  const last = Date.parse(end)
  for (const date = new Date(start); date.getTime() <= last; date.setUTCDate(date.getUTCDate() + 1)) {
    days.push(date.toISOString().slice(0, 10))
  }
  return days
}

const readingsByDay = daysBetween('2023-01-16', '2025-01-15').map(day => ({
  date: `${day}T12:00:00`, value: 10000,
}))
const uncolored = new Set(['2024-06-10', '2024-06-11', '2024-06-12'])
const originalPreset = useDatePreferencesStore.getState().preset

const baseOffer: EnergyOffer = {
  id: 'base', provider_id: 'p', name: 'Base', offer_type: 'BASE', subscription_price: 30, base_price: 0.2,
}

function renderCalcs(readings: MeasureReading[] = readingsByDay, offer: EnergyOffer = tempoOffer) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const hook = renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: pdlDetails, selectedOffer: offer, hcHpCalculationTrigger: 0,
  }), { wrapper })
  return { ...hook, queryClient }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path, params) => {
    if (path !== 'tempo/days') throw new Error(`Chemin inattendu : ${path}`)
    const days = daysBetween(String(params?.start_date), String(params?.end_date))
    return {
      success: true, timestamp: TS,
      data: days.filter(day => !uncolored.has(day)).map(date => ({ date, color: 'BLUE' })),
    }
  })
})

afterEach(() => {
  act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
  vi.useRealTimers()
})

async function laisserPasserLesNotifications() {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0))
    await new Promise(resolve => setTimeout(resolve, 0))
  })
}

describe('useConsumptionEuroCalcs : jours sans couleur Tempo', () => {
  it('demande et met en cache les couleurs dès la veille de la plus ancienne période glissante', async () => {
    const { queryClient } = renderCalcs()
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('tempo/days', {
      start_date: '2023-01-15', end_date: '2026-12-21',
    }))
    const queries = queryClient.getQueryCache().findAll({ queryKey: ['tempo-days'] })
    expect(queries.map(query => query.queryKey)).toContainEqual(['tempo-days', '2023-01-15', '2026-12-21'])
  })

  it('exclut les trois jours sans couleur des kWh, des euros et du prorata de juin', async () => {
    const { result } = renderCalcs()
    await waitFor(() => expect(result.current.yearlyCosts[0]?.tempoUncoloredDays).toBe(3))
    const [current, previous] = result.current.yearlyCosts
    expect(current).toMatchObject({
      tempoUncoloredFirstDay: '2024-06-10', tempoUncoloredLastDay: '2024-06-12',
      totalKwh: 3630, hpKwh: 3630, hcKwh: 0, hcCost: 0, days: 363,
    })
    expect(current.hpCost).toBeCloseTo(726)
    expect(current.consumptionCost).toBeCloseTo(726)
    const june = current.months.find(month => month.month === '2024-06')
    expect(june?.daysWithData).toBe(27)
    expect(june?.subscriptionCost).toBeCloseTo(27)
    expect(previous.tempoUncoloredDays).toBe(0)
  })

  it('compte une seule fois le jour Tempo sans couleur partagé par deux relevés de part et d’autre de minuit', async () => {
    const { result } = renderCalcs([
      { date: '2024-06-12T23:00:00', value: 10000 },
      { date: '2024-06-13T03:00:00', value: 10000 },
      { date: '2024-06-13T12:00:00', value: 10000 },
    ])
    await waitFor(() => expect(result.current.yearlyCosts[0]).toMatchObject({
      tempoUncoloredDays: 1, tempoUncoloredFirstDay: '2024-06-12', tempoUncoloredLastDay: '2024-06-12',
      days: 1, totalKwh: 10, hpKwh: 10, hcKwh: 0, hcCost: 0, hpCost: 2, consumptionCost: 2,
    }))
  })

  it('redemande les couleurs depuis la veille de la période précédente en passant à l’année Tempo', async () => {
    renderCalcs()
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('tempo/days', expect.anything()))
    act(() => useDatePreferencesStore.getState().setPreset('tempo'))
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('tempo/days', {
      start_date: '2023-08-31', end_date: '2026-12-21',
    }))
  })

  it('ne demande aucune couleur en l’absence de relevés', async () => {
    renderCalcs([])
    await laisserPasserLesNotifications()
    expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('tempo/days')
  })

  it('chiffre une offre Base sans demander de couleurs ni attendre la requête Tempo désactivée', async () => {
    const { result } = renderCalcs(readingsByDay, baseOffer)
    await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(2))
    const [current] = result.current.yearlyCosts
    expect(current.totalKwh).toBe(3660)
    expect(current.consumptionCost).toBeCloseTo(732)
    expect(current.tempoUncoloredDays).toBeUndefined()
    expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('tempo/days')
  })

  it('attend les couleurs avant de publier les coûts ou les jours exclus', async () => {
    vi.mocked(apiClient.get).mockImplementation(() => new Promise(() => {}))
    const { result } = renderCalcs()
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('tempo/days', expect.anything()))
    await laisserPasserLesNotifications()
    expect(result.current.yearlyCosts).toEqual([])
  })

  it.each(['rejet', 'réponse success:false', 'calendrier vide'])(
    'conserve les deux périodes et signale tous les jours non chiffrables en cas de %s', async (scenario) => {
      if (scenario === 'rejet') {
        vi.mocked(apiClient.get).mockRejectedValue(new Error('Calendrier indisponible'))
      } else {
        vi.mocked(apiClient.get).mockResolvedValue({ success: scenario === 'calendrier vide', data: [], timestamp: TS })
      }
      const { result } = renderCalcs()
      await waitFor(() => {
        expect(result.current.yearlyCosts).toHaveLength(2)
        const [current, previous] = result.current.yearlyCosts
        const totals = { totalKwh: 0, consumptionCost: 0, subscriptionCost: 0, days: 0 }
        expect(current).toMatchObject({ ...totals, tempoUncoloredDays: 366 })
        expect(previous).toMatchObject({ ...totals, tempoUncoloredDays: 365 })
      })
    },
  )
})
