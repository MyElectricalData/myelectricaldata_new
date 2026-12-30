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
const compteurMidi = { ranges: ['01:00-07:00', '12:00-14:00'] }
const commun = { id: 'offre', provider_id: 'p', subscription_price: 0 }
const prixBase = { base_price: 0.2, base_price_weekend: 0.1 }
const prixHc = { hc_price: 0.1, hp_price: 0.3, hc_price_weekend: 0.05, hp_price_weekend: 0.05 }
const edfBase = { ...commun, ...prixBase, providerName: 'EDF', name: 'Zen Week-End', offer_type: 'BASE_WEEKEND' } as const
const engie = { ...edfBase, providerName: 'Engie', name: 'Happy Week-end' } as const
const edfHc = { ...commun, ...prixHc, providerName: 'EDF', name: 'Zen Week-End Plus', offer_type: 'HC_WEEKEND' } as const
const enercoop = { ...edfHc, providerName: 'Enercoop', name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND' } as const
const ohm = { ...enercoop, providerName: 'OHM', name: 'Week-end' } as const
const alternaBase = { ...edfBase, providerName: 'Alterna', name: 'Base week-end' } as const
const alternaHc = { ...edfHc, providerName: 'Alterna', name: 'HC week-end' } as const
const alternaNuit = { ...enercoop, providerName: 'Alterna', name: 'Nuit et week-end' } as const
const historique = { ...enercoop, offer_type: 'WEEKEND' } as const

function heures(jour: string, ...horaires: string[]) {
  return horaires.map(horaire => `${jour}T${horaire}:00`)
}

const semaine = [
  ...heures('2026-07-10', '12:00', '22:00', '23:00'), ...heures('2026-07-11', '00:00', '12:00'),
  ...heures('2026-07-12', '23:00'), ...heures('2026-07-13', '00:00', '06:00'),
  ...heures('2026-07-14', '12:00'), ...heures('2026-07-15', '05:00', '22:00'),
]

const tarifsSemaine = [
  [edfBase, 18, 18], [engie, 18, 18], [alternaBase, 19, 19],
  [edfHc, 13, 17], [alternaHc, 15.5, 17.5], [enercoop, 17, 17],
  [ohm, 15.5, 17.5], [alternaNuit, 19.5, 19.5], [historique, 19.5, 19.5],
] as const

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

function verifierMois(periode: YearlyCost, mois: string, hc: number, hp: number) {
  const detail = periode.months.find(m => m.month === mois)
  expect.soft(detail?.hcCost, `HC ${mois}`).toBeCloseTo(hc)
  expect.soft(detail?.hpCost, `HP ${mois}`).toBeCloseTo(hp)
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.mocked(apiClient.get).mockReset()
})

afterEach(() => {
  act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
  vi.useRealTimers()
})

function bilan(offre: SelectedOfferWithProvider, dates = semaine, config: object = compteur) {
  return renderCalcs(offre, dates, config).current.yearlyCosts[0]
}

describe('Tarifs de week-end sur la page Euro', () => {
  afterEach(() => {
    const chemins = vi.mocked(apiClient.get).mock.calls.map(([path]) => path)
    expect(chemins).not.toContain('tempo/days')
    expect(chemins).not.toContain('zen-flex/days')
  })

  it.each(tarifsSemaine)('$providerName, $offer_type sur les deux compteurs', (offre, nuit, midi) => {
    expect.soft(bilan(offre).consumptionCost, 'compteur de nuit').toBeCloseTo(nuit)
    expect(bilan(offre, semaine, compteurMidi).consumptionCost, 'compteur avec plage à midi').toBeCloseTo(midi)
  })

  describe('Jour civil de Paris depuis New York', () => {
    let originalTZ: string | undefined
    beforeAll(() => {
      originalTZ = process.env.TZ
      process.env.TZ = 'America/New_York'
    })
    afterAll(() => {
      if (originalTZ === undefined) delete process.env.TZ
      else process.env.TZ = originalTZ
    })

    it.each([
      ['2026-07-11T00:30:00+02:00', 1, 0.5], ['2026-07-13T00:30:00+02:00', 2, 1],
      ['2026-07-14T00:30:00+02:00', 1, 0.5], ['2026-07-15T00:30:00+02:00', 2, 1],
    ] as const)('facture le relevé du %s au tarif parisien', (date, base, nuit) => {
      expect.soft(bilan(edfBase, [date]).consumptionCost).toBeCloseTo(base)
      expect(bilan(enercoop, [date]).consumptionCost).toBeCloseTo(nuit)
    })
  })

  it.each([
    [{ ...edfBase, base_price: '0.20000', base_price_weekend: '0.10000' }, 18],
    [{ ...enercoop, hc_price: '0.10000', hp_price: '0.30000', hc_price_weekend: '0.05000', hp_price_weekend: '0.05000' }, 17],
  ] as const)('accepte les prix de $providerName en chaînes', (offre, euros) => {
    expect(bilan(offre as unknown as SelectedOfferWithProvider).consumptionCost).toBeCloseTo(euros)
  })

  describe.each([
    [edfBase, 2, 1], [ohm, 3, 0.5], [edfHc, 3, 0.5],
  ] as const)('$providerName, $name aux bornes du week-end', (offre, ordinaire, reduit) => {
    it.each([
      ['2026-07-10T23:30:00', ordinaire], ['2026-07-11T00:00:00', reduit],
      ['2026-07-12T23:30:00', reduit], ['2026-07-13T00:00:00', ordinaire],
    ] as const)('facture le relevé du %s', (date, euros) => {
      expect(bilan(offre, [date], compteurMidi).consumptionCost).toBeCloseTo(euros)
    })
  })

  describe.each(['2026-04-06', '2026-05-14'])('Jour férié mobile du %s', jour => {
    it.each([
      [edfBase, 1], [engie, 1], [edfHc, 0.5], [enercoop, 0.5], [ohm, 3], [alternaNuit, 3],
    ] as const)('$providerName, $name à midi', (offre, euros) => {
      expect(bilan(offre, heures(jour, '12:00')).consumptionCost).toBeCloseTo(euros)
    })
  })

  const finJuillet = ['2026-07-31T23:30:00', '2026-08-01T00:30:00']
  it('conserve le tarif de base de chaque jour dans le détail mensuel', () => {
    const periode = bilan(edfBase, finJuillet)
    expect.soft(periode.months).toMatchObject([
      { month: '2026-07', consumptionCost: 2 }, { month: '2026-08', consumptionCost: 1 },
    ])
    expect(periode.consumptionCost).toBeCloseTo(3)
  })

  it('conserve les deux prix creux EDF dans leurs mois respectifs', () => {
    const periode = bilan(edfHc, finJuillet)
    verifierMois(periode, '2026-07', 1, 0)
    verifierMois(periode, '2026-08', 0.5, 0)
  })

  it.each([edfHc, enercoop, ohm])('$providerName classe samedi et dimanche midi en heures creuses', offre => {
    expect(bilan(offre, ['2026-07-11T12:00:00', '2026-07-12T12:00:00']))
      .toMatchObject({ hcKwh: 20, hpKwh: 0, hcCost: 1 })
  })

  describe.each([
    [enercoop, [0, 3], [1, 0]], [ohm, [1, 0], [0, 3]], [edfHc, [1, 0], [0, 3]],
  ] as const)('$providerName avec un compteur saisonnier', (offre, midi, nuit) => {
    const saisons = {
      ...compteur, seasons: { since: '2026-05-01', winter: compteur.ranges, summer: ['02:00-06:00', '12:00-16:00'] },
    }
    it.each([['13:00', midi], ['23:00', nuit]] as const)('répartit le coût du relevé de %s', (heure, [hcCost, hpCost]) => {
      expect(bilan(offre, heures('2026-07-15', heure), saisons)).toMatchObject({ hcCost, hpCost })
    })
  })

  it.each([[edfBase, 2], [edfHc, 1], [enercoop, 1], [ohm, 1]] as const)(
    '$providerName, $name sans prix de week-end', (offre, euros) => {
      const sansPrix = { ...offre, base_price_weekend: null, hc_price_weekend: null, hp_price_weekend: null }
      expect(bilan(sansPrix as unknown as SelectedOfferWithProvider, heures('2026-07-11', '12:00')).consumptionCost)
        .toBeCloseTo(euros)
    },
  )

  // Jour choisi de Zen Week-End Plus, coché « entièrement en heures creuses » sur le compteur (2 = mercredi)
  it.each([[edfHc, 1], [edfBase, 2], [enercoop, 3]] as const)(
    '$providerName, $offer_type un mercredi coché sur le compteur', (offre, euros) => {
      expect(bilan(offre, heures('2026-07-15', '12:00'), { ...compteur, full_offpeak_weekdays: [2] }).consumptionCost)
        .toBeCloseTo(euros)
    },
  )

  it('applique la règle historique sans fournisseur', () => {
    expect(bilan({ ...enercoop, providerName: undefined }).consumptionCost).toBeCloseTo(19.5)
  })
})

describe('Témoins sur les onze relevés', () => {
  const edf = { ...commun, providerName: 'EDF' }
  const ete = { hc_price_summer: 0.1, hp_price_summer: 0.15, hc_price_winter: 0.2, hp_price_winter: 0.3 }
  it.each([
    [{ ...edf, name: 'Base', offer_type: 'BASE', base_price: 0.2 }, 22], // 11 × 2
    [{ ...edf, name: 'Heures creuses', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.3 }, 19], // 7 × 1 + 4 × 3
    [{ ...commun, providerName: 'Octopus Energy', name: 'Octopus Eco Fixe HPHC', offer_type: 'SEASONAL', ...ete }, 13], // 7 × 1 + 4 × 1,5
  ] as const)('$name conserve son tarif', (offre, euros) => {
    expect(bilan(offre).consumptionCost).toBeCloseTo(euros)
  })

  const jours = [...new Set(semaine.map(date => date.slice(0, 10)))]
  it('applique les heures creuses fixes de Tempo sur les jours bleus', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ success: true, timestamp: TS, data: jours.map(date => ({ date, color: 'BLUE' })) })
    const offre = { ...edf, name: 'Tempo', offer_type: 'TEMPO', tempo_blue_hc: 0.1, tempo_blue_hp: 0.3 }
    const result = renderCalcs(offre, semaine)
    await waitFor(() => expect(result.current.yearlyCosts[0]?.consumptionCost).toBeCloseTo(19)) // 7 × 1 + 4 × 3
  })

  it('applique la grille Éco de Zen Flex malgré le nom Week-End', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ success: true, timestamp: TS, data: jours.map(date => ({ date, day_type: 'ECO' })) })
    const offre = { ...edf, ...ete, name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL' }
    const result = renderCalcs(offre, semaine)
    await waitFor(() => expect(result.current.yearlyCosts[0]?.zenFlexUnknownDays).toBe(0))
    expect(result.current.yearlyCosts[0].consumptionCost).toBeCloseTo(12.5) // 8 × 1 + 3 × 1,5
  })
})
