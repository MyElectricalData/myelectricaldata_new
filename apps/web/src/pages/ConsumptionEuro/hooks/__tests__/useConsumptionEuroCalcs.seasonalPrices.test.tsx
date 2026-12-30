import type { ReactNode } from 'react'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import type { APIResponse, EnedisMeasure, PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import type { SelectedOfferWithProvider, YearlyCost } from '../../types/euro.types'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

declare const process: { env: { TZ?: string } }

const PDL_ID = '12345678901234'
const TS = '2026-12-30T12:00:00Z'
const originalPreset = useDatePreferencesStore.getState().preset
const compteur = { ranges: ['22:00-06:00'] }
const offresCompteur = [
  ['Octopus Energy', 'Octopus Eco Fixe HPHC'],
  ['LLUM', 'CU4'],
  ['LLUM', 'MU4'],
] as const

function saisonniere(providerName: string, name: string): SelectedOfferWithProvider {
  return {
    id: 'offre', provider_id: 'p', providerName, name, offer_type: 'SEASONAL', subscription_price: 0,
    hc_price_winter: 0.2, hp_price_winter: 0.3, hc_price_summer: 0.1, hp_price_summer: 0.15,
  }
}

const octopus = saisonniere(...offresCompteur[0])
const enercoop = saisonniere('Enercoop', 'FlexiWatt 2 saisons')
const pointeMobile = { ...enercoop, name: 'FlexiWatt 2 saisons + Pointe Mobile', peak_day_price: 0.5 }

function heures(jour: string, ...horaires: string[]) {
  return horaires.map(horaire => `${jour}T${horaire}:00`)
}

function renderCalcs(selectedOffer: SelectedOfferWithProvider, dates: string[], offpeakHours: object = compteur) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const readings = dates.map(date => ({ date, value: 10000 }))
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const selectedPDLDetails = { offpeak_hours: offpeakHours } as PDL
  return renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails, selectedOffer, hcHpCalculationTrigger: 0,
  }), { wrapper }).result
}

function calendrierTempo(rouges: string[] = [], sansCouleur: string[] = []) {
  vi.mocked(apiClient.get).mockImplementation(async (path, params) => {
    if (path !== 'tempo/days') throw new Error(`Chemin inattendu : ${path}`)
    const data = []
    const fin = Date.parse(String(params?.end_date))
    for (const date = new Date(String(params?.start_date)); date.getTime() <= fin; date.setUTCDate(date.getUTCDate() + 1)) {
      const jour = date.toISOString().slice(0, 10)
      if (!sansCouleur.includes(jour)) data.push({ date: jour, color: rouges.includes(jour) ? 'RED' : 'BLUE' })
    }
    return { success: true, data, timestamp: TS }
  })
}

function sansRequeteTempo() {
  expect(vi.mocked(apiClient.get).mock.calls.map(([path]) => path)).not.toContain('tempo/days')
}

function verifierMois(periode: YearlyCost, mois: string, hc: number, hp: number) {
  const detail = periode.months.find(m => m.month === mois)
  expect.soft(detail?.hcCost, `HC ${mois}`).toBeCloseTo(hc)
  expect.soft(detail?.hpCost, `HP ${mois}`).toBeCloseTo(hp)
}

async function periodePointe(dates: string[]) {
  const result = renderCalcs(pointeMobile, dates)
  await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
  return result.current.yearlyCosts[0]
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.mocked(apiClient.get).mockReset()
  calendrierTempo()
})

afterEach(() => {
  act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
  vi.useRealTimers()
})

describe('Offres saisonnières sans Pointe Mobile', () => {
  afterEach(sansRequeteTempo)

  it.each(offresCompteur)('%s, %s passe au prix d’été le 1er avril', (fournisseur, nom) => {
    const [periode] = renderCalcs(saisonniere(fournisseur, nom), [
      ...heures('2026-03-31', '14:00', '23:00'), ...heures('2026-04-01', '14:00', '23:00'),
    ]).current.yearlyCosts
    verifierMois(periode, '2026-03', 2, 3)
    verifierMois(periode, '2026-04', 1, 1.5)
    expect(periode.consumptionCost).toBeCloseTo(7.5)
  })

  it.each(offresCompteur)('%s, %s passe au prix d’hiver le 1er novembre', (fournisseur, nom) => {
    const [periode] = renderCalcs(saisonniere(fournisseur, nom), [
      ...heures('2026-10-31', '14:00', '23:00'), ...heures('2026-11-01', '14:00', '23:00'),
    ]).current.yearlyCosts
    verifierMois(periode, '2026-10', 1, 1.5)
    verifierMois(periode, '2026-11', 2, 3)
  })

  it('applique le prix de chaque saison à Octopus Eco Fixe Base', () => {
    const offre = {
      ...octopus, name: 'Octopus Eco Fixe Base',
      hc_price_winter: 0.25, hp_price_winter: 0.25, hc_price_summer: 0.15, hp_price_summer: 0.15,
    }
    const [periode] = renderCalcs(offre, ['2026-01-15T14:00:00', '2026-07-15T14:00:00']).current.yearlyCosts
    expect(periode.consumptionCost).toBeCloseTo(4)
  })

  describe('Jour civil de Paris depuis un navigateur à New York', () => {
    let originalTZ: string | undefined
    beforeAll(() => {
      originalTZ = process.env.TZ
      process.env.TZ = 'America/New_York'
    })
    afterAll(() => {
      if (originalTZ === undefined) delete process.env.TZ
      else process.env.TZ = originalTZ
    })

    it('rattache les relevés Octopus au mois et au tarif de Paris', () => {
      const [periode] = renderCalcs(octopus, [
        '2026-04-01T00:30:00+02:00', '2026-11-01T00:30:00+01:00',
      ]).current.yearlyCosts
      verifierMois(periode, '2026-04', 1, 0)
      verifierMois(periode, '2026-11', 2, 0)
    })

    it.each([
      ['2026-07-14T00:30:00+02:00', 1, 0],
      ['2026-07-16T00:30:00+02:00', 0, 1.5],
    ] as const)('classe le relevé Enercoop du %s selon le jour parisien', (date, hc, hp) => {
      const [periode] = renderCalcs(enercoop, [date]).current.yearlyCosts
      verifierMois(periode, '2026-07', hc, hp)
    })
  })

  it('applique les plages Enercoop de semaine en été', () => {
    const [periode] = renderCalcs(enercoop, heures('2026-07-15',
      '03:00', '10:00', '11:00', '16:00', '17:00', '23:00',
    )).current.yearlyCosts
    expect.soft(periode).toMatchObject({ hcKwh: 20, hpKwh: 40 })
    expect.soft(periode.hcCost).toBeCloseTo(2)
    expect(periode.hpCost).toBeCloseTo(6)
  })

  it('applique les plages Enercoop de semaine en hiver', () => {
    const [periode] = renderCalcs(enercoop, heures('2026-01-14',
      '06:00', '07:00', '12:00', '13:00', '15:00', '16:00', '23:00',
    )).current.yearlyCosts
    expect.soft(periode).toMatchObject({ hcKwh: 30, hpKwh: 40 })
    expect.soft(periode.hcCost).toBeCloseTo(6)
    expect(periode.hpCost).toBeCloseTo(12)
  })

  it('change les plages Enercoop entre octobre et novembre', () => {
    const [periode] = renderCalcs(enercoop, [
      ...heures('2026-10-30', '11:00', '14:00'), ...heures('2026-11-02', '11:00', '14:00'),
    ]).current.yearlyCosts
    verifierMois(periode, '2026-10', 2, 0)
    verifierMois(periode, '2026-11', 2, 3)
  })

  it('classe les jours fériés, le samedi et le dimanche entièrement en heures creuses', () => {
    const [periode] = renderCalcs(enercoop, [
      '2026-04-06T20:00:00', '2026-07-14T20:00:00', '2026-07-18T20:00:00', '2026-07-19T20:00:00',
    ]).current.yearlyCosts
    expect.soft(periode).toMatchObject({ hcKwh: 40, hpKwh: 0 })
    expect(periode.consumptionCost).toBeCloseTo(4)
  })

  it('classe le jeudi 16 juillet à 20 h en heures pleines', () => {
    const [periode] = renderCalcs(enercoop, heures('2026-07-16', '20:00')).current.yearlyCosts
    expect.soft(periode.hpKwh).toBe(10)
    expect(periode.hpCost).toBeCloseTo(1.5)
  })

  it('ignore les jours entièrement creux et les plages saisonnières du compteur chez Enercoop', () => {
    const [periode] = renderCalcs(enercoop, heures('2026-07-15', '12:00', '19:00'), {
      ...compteur, full_offpeak_weekdays: [0, 1, 2, 3, 4, 5, 6],
      seasons: { since: '2025-01-01', winter: ['18:00-20:00'], summer: ['18:00-20:00'] },
    }).current.yearlyCosts
    expect.soft(periode.hcCost).toBeCloseTo(1)
    expect(periode.hpCost).toBeCloseTo(1.5)
  })
})

const courbeJanvier = [...heures('2026-01-14', '12:00', '14:00'), ...heures('2026-01-15', '12:00')]

describe('Enercoop et les jours de Pointe Mobile', () => {
  it('facture la pointe uniquement sur les heures pleines du jour rouge', async () => {
    calendrierTempo(['2026-01-14'])
    const periode = await periodePointe(courbeJanvier)
    expect.soft(periode).toMatchObject({ hcKwh: 10, hpKwh: 20 })
    expect.soft(periode.hcCost).toBeCloseTo(2)
    expect.soft(periode.hpCost).toBeCloseTo(8)
    expect(periode.consumptionCost).toBeCloseTo(10)
  })

  it('conserve les tarifs ordinaires sans Pointe Mobile sur les mêmes relevés', () => {
    calendrierTempo(['2026-01-14'])
    const [periode] = renderCalcs(enercoop, courbeJanvier).current.yearlyCosts
    sansRequeteTempo()
    expect.soft(periode.hcCost).toBeCloseTo(2)
    expect(periode.hpCost).toBeCloseTo(6)
  })

  it('compte les quinze premiers jours rouges depuis novembre, y compris les jours sans relevé', async () => {
    calendrierTempo([
      '2024-12-02', '2024-12-03', '2024-12-04', '2024-12-05', '2024-12-06',
      '2024-12-09', '2024-12-10', '2024-12-11', '2024-12-12', '2024-12-13',
      '2024-12-16', '2024-12-17', '2024-12-18', '2024-12-19', '2025-01-28', '2025-02-04',
    ])
    const periode = await periodePointe(['2025-01-28T12:00:00', '2025-02-04T12:00:00', '2026-01-20T12:00:00'])
    expect.soft(periode.months.find(m => m.month === '2025-01')?.consumptionCost).toBeCloseTo(5)
    expect.soft(periode.months.find(m => m.month === '2025-02')?.consumptionCost).toBeCloseTo(3)
    expect.soft(periode.consumptionCost).toBeCloseTo(11)
    expect(apiClient.get).toHaveBeenCalledWith('tempo/days', { start_date: '2024-11-01', end_date: '2026-12-30' })
  })

  it('exclut et signale les jours d’hiver sans couleur et chiffre ceux d’été', async () => {
    calendrierTempo([], ['2026-01-15', '2026-07-15'])
    const periode = await periodePointe(['2026-01-14T12:00:00', '2026-01-15T12:00:00', '2026-07-15T12:00:00'])
    expect.soft(periode.tempoUncoloredDays).toBe(1)
    expect.soft(periode.tempoUncoloredFirstDay).toBe('2026-01-15')
    expect.soft(periode.tempoUncoloredLastDay).toBe('2026-01-15')
    expect.soft(periode).toMatchObject({ totalKwh: 20, days: 2 })
    expect(periode.consumptionCost).toBeCloseTo(4)
  })

  it('utilise la couleur du jour civil de Paris dès minuit', async () => {
    calendrierTempo(['2026-01-14'], ['2026-01-15'])
    const periode = await periodePointe(['2026-01-14T12:00:00+01:00', '2026-01-15T00:30:00+01:00'])
    expect.soft(periode.totalKwh).toBe(10)
    expect.soft(periode.tempoUncoloredFirstDay).toBe('2026-01-15')
    expect(periode.consumptionCost).toBeCloseTo(5)
  })

  it('attend la réponse du calendrier avant de publier les coûts', async () => {
    vi.mocked(apiClient.get).mockImplementation(() => new Promise(() => {}))
    const result = renderCalcs(pointeMobile, courbeJanvier)
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(result.current.yearlyCosts).toEqual([])
    expect(apiClient.get).toHaveBeenCalledWith('tempo/days', expect.anything())
  })
})

describe('Témoins, inchangés', () => {
  const releves = [...heures('2026-01-14', '14:00', '23:00'), ...heures('2026-07-15', '14:00', '23:00')]
  const offreBase = { id: 'base', provider_id: 'p', name: 'Base', offer_type: 'BASE', subscription_price: 0, base_price: 0.2 }
  afterEach(sansRequeteTempo)

  it('facture les quatre relevés BASE au prix unique', () => {
    const [periode] = renderCalcs(offreBase, releves).current.yearlyCosts
    expect(periode.consumptionCost).toBeCloseTo(8)
  })

  it('applique les prix HC_HP du compteur en janvier et juillet', () => {
    const [periode] = renderCalcs({
      ...offreBase, name: 'Heures creuses', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2,
    }, releves).current.yearlyCosts
    expect(periode.hcCost).toBeCloseTo(2)
    expect(periode.hpCost).toBeCloseTo(4)
  })

  it('applique les prix Sobriété et Éco de Zen Flex', async () => {
    vi.mocked(apiClient.get).mockImplementation(async path => {
      if (path !== 'zen-flex/days') throw new Error(`Chemin inattendu : ${path}`)
      return {
        success: true, timestamp: TS,
        data: [{ date: '2026-01-14', day_type: 'SOBRIETE' }, { date: '2026-07-15', day_type: 'ECO' }],
      }
    })
    const offre = {
      ...saisonniere('EDF', 'Zen Week-End - Option Flex'), hp_price_winter: 0.7, hc_price_summer: 0.15, hp_price_summer: 0.25,
    }
    const result = renderCalcs(offre, ['2026-01-14T12:00:00', '2026-07-15T12:00:00'])
    await waitFor(() => expect(result.current.yearlyCosts[0]?.zenFlexUnknownDays).toBe(0))
    const [periode] = result.current.yearlyCosts
    verifierMois(periode, '2026-01', 0, 7)
    verifierMois(periode, '2026-07', 0, 2.5)
    expect(periode.consumptionCost).toBeCloseTo(9.5)
  })

  it('se replie sur le prix d’hiver quand les prix d’été sont absents', () => {
    // L’API peut renvoyer null pour ces prix optionnels.
    const offre = { ...octopus, hc_price_summer: null, hp_price_summer: null } as unknown as SelectedOfferWithProvider
    const [periode] = renderCalcs(offre, heures('2026-07-15', '14:00')).current.yearlyCosts
    expect(periode.consumptionCost).toBeCloseTo(3)
  })
})
