import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { YearlyProductionCards } from '@/pages/Production/components/YearlyProductionCards'
import { useProductionCalcs } from '@/pages/Production/hooks/useProductionCalcs'
import { DATE_PRESET_LABELS, type DatePreset, useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { daysBetween } from '@/test/history'
import type { EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { YearlyStatCards } from '../components/YearlyStatCards'
import { useConsumptionCalcs } from '../hooks/useConsumptionCalcs'

vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn() } }))

const writeText = vi.fn(async (_texte: string) => {})
const { preset, customDate } = useDatePreferencesStore.getState()

beforeEach(() => {
  vi.stubEnv('TZ', 'Europe/Paris')
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  useDatePreferencesStore.setState({ preset: 'rolling', customDate: { day: 13, month: 10 } })
})

afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset, customDate })
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function Consommation({ mesure }: { mesure: EnedisMeasure }) {
  const { preset } = useDatePreferencesStore()
  const { chartData } = useConsumptionCalcs({
    consumptionData: mesure, maxPowerData: null, detailData: null, selectedPDL: 'pdl',
    selectedPDLDetails: null, hcHpCalculationTrigger: 0, detailDateRange: null,
  })
  if (preset !== 'rolling' && chartData.byYearPreset?.length) {
    const reference = { calendar: '1er janvier', tempo: '1er septembre', custom: '13 octobre' }[preset]
    return <YearlyStatCards
      chartData={{ ...chartData, byYear: chartData.byYearPreset }}
      consumptionData={mesure}
      title={`Consommation à partir du ${reference} (${DATE_PRESET_LABELS[preset]})`}
    />
  }
  return <YearlyStatCards chartData={chartData} consumptionData={mesure} />
}

function Production({ mesure }: { mesure: EnedisMeasure }) {
  const { chartData } = useProductionCalcs({ productionData: mesure, detailData: null })
  return <YearlyProductionCards chartData={chartData} productionData={mesure} />
}

function afficher(fin = '2026-12-29', debut = '2024-01-01', grandeurMetier: 'CONS' | 'PROD' = 'CONS') {
  const releves = daysBetween(debut, fin).map((date, i) => ({ date, value: 10000 + i }))
  const mesure = buildMeasure(releves, { grandeurMetier, unite: 'Wh', pas: 'P1D' })
  render(
    <QueryClientProvider client={new QueryClient()}>
      {grandeurMetier === 'CONS' ? <Consommation mesure={mesure} /> : <Production mesure={mesure} />}
    </QueryClientProvider>,
  )
  return releves
}

interface Bornes {
  startDate: string
  endDate: string
}

interface Carte extends Bornes {
  year: string
  interval_readings: { date: string; value_wh: number }[]
  total_readings: number
}

function copier<T = Carte & { consommation_wh: number }>(bouton: HTMLElement): T {
  writeText.mockClear()
  fireEvent.click(bouton)
  expect(writeText).toHaveBeenCalledOnce()
  return JSON.parse(writeText.mock.calls[0][0])
}

const boutonsKwh = () => screen.getAllByTitle('Exporter les données')
const sommeWh = (carte: Carte) => carte.interval_readings.reduce((total, r) => total + r.value_wh, 0)
const dateFr = (jour: string) => jour.split('-').reverse().join('/')

function verifierDates(carte: Carte, index: number, debut: string, fin: string) {
  const startDate = dateFr(debut)
  const endDate = dateFr(fin)
  expect.soft(carte, `Dates exportées en ${carte.year}`).toMatchObject({ startDate, endDate })
  expect.soft(screen.getAllByText(/→/)[index]).toHaveTextContent(`${startDate} → ${endDate}`)
}

type Periode = [libelle: string, debut: string, fin: string, jours: number]
const cas: { preset: DatePreset; fin: string; debut?: string; periodes: Periode[] }[] = [
  { preset: 'rolling', fin: '2026-12-29', periodes: [
    ['2026', '2025-12-30', '2026-12-29', 365],
    ['2025', '2024-12-30', '2025-12-29', 365],
    ['2024', '2023-12-30', '2024-12-29', 364],
  ] },
  { preset: 'rolling', fin: '2026-03-15', periodes: [
    ['2026', '2025-03-16', '2026-03-15', 365],
    ['2025', '2024-03-16', '2025-03-15', 365],
    ['2024', '2023-03-16', '2024-03-15', 75],
  ] },
  { preset: 'rolling', debut: '2026-03-01', fin: '2028-02-29', periodes: [
    ['2028', '2027-03-01', '2028-02-29', 366],
    ['2027', '2026-03-01', '2027-02-28', 365],
  ] },
  { preset: 'calendar', fin: '2026-12-29', periodes: [
    ['2026', '2026-01-01', '2026-12-29', 363],
    ['2025', '2025-01-01', '2025-12-31', 365],
    ['2024', '2024-01-01', '2024-12-31', 366],
  ] },
  { preset: 'tempo', fin: '2026-12-29', periodes: [
    ['2026-2027', '2026-09-01', '2026-12-29', 120],
    ['2025-2026', '2025-09-01', '2026-08-31', 365],
    ['2024-2025', '2024-09-01', '2025-08-31', 365],
    ['2023-2024', '2023-09-01', '2024-08-31', 244],
  ] },
  { preset: 'custom', fin: '2026-12-29', periodes: [
    ['2026-2027', '2026-10-13', '2026-12-29', 78],
    ['2025-2026', '2025-10-13', '2026-10-12', 365],
    ['2024-2025', '2024-10-13', '2025-10-12', 365],
    ['2023-2024', '2023-10-13', '2024-10-12', 286],
  ] },
]

it.each(cas)('exporte chaque jour une seule fois en $preset au $fin', ({ preset, debut, fin, periodes }) => {
  useDatePreferencesStore.setState({ preset })
  const releves = afficher(fin, debut)
  const cartes = boutonsKwh().map(bouton => copier(bouton))
  expect.soft(cartes.length).toBe(periodes.length)

  periodes.forEach(([libelle, debut, fin, jours], index) => {
    const carte = cartes[index]
    if (!carte) return
    const lignes = carte.interval_readings
    // La carte la plus ancienne peut commencer avant le premier relevé disponible.
    const attendus = releves.filter(r => r.date >= debut && r.date <= fin)
    const wh = attendus.reduce((total, r) => total + r.value, 0)
    verifierDates(carte, index, debut, fin)
    expect.soft({
      libelle: carte.year, premier: lignes[0]?.date, dernier: lignes[lignes.length - 1]?.date,
      nombre: carte.total_readings, longueur: lignes.length, somme: sommeWh(carte), total: carte.consommation_wh,
    }, `Relevés du ${debut} au ${fin}`).toEqual({
      libelle, premier: attendus[0].date, dernier: fin,
      nombre: jours, longueur: jours, somme: wh, total: wh,
    })
  })

  // En ordre chronologique, la suite complète détecte les doublons et les trous entre cartes.
  const dates = cartes.reverse().flatMap(carte => carte.interval_readings.map(r => r.date))
  expect(dates).toHaveLength(releves.length)
  expect(dates).toEqual(releves.map(r => r.date))
})

it('exporte les bornes glissantes à minuit UTC dans le JSON global', () => {
  afficher()
  const byYear = copier<Bornes[]>(screen.getByRole('button', { name: 'Export JSON' }))
  expect(byYear[0]).toMatchObject({
    startDate: '2025-12-30T00:00:00.000Z',
    endDate: '2026-12-29T00:00:00.000Z',
  })
})

describe.each(['Europe/Paris', 'America/New_York', 'Pacific/Auckland'])('Navigateur en %s', zone => {
  beforeEach(() => { vi.stubEnv('TZ', zone) })

  it('affiche et exporte les dates de consommation en kWh', () => {
    afficher()
    verifierDates(copier(boutonsKwh()[0]), 0, '2025-12-30', '2026-12-29')
  })

  it('affiche et exporte les dates et le total de production', () => {
    afficher('2026-12-29', '2024-01-01', 'PROD')
    // En production, le premier bouton après l’export global n’a pas de titre.
    const [, premiereCarte] = screen.getAllByRole('button')
    const carte = copier<Carte & { production_wh: number }>(premiereCarte)
    verifierDates(carte, 0, '2025-12-30', '2026-12-29')
    expect(sommeWh(carte)).toBe(carte.production_wh)
  })
})

it('conserve les noms et l’ordre des champs du JSON d’une carte kWh', () => {
  afficher()
  expect(Object.keys(copier(boutonsKwh()[0]))).toEqual([
    'year', 'startDate', 'endDate', 'consommation_kwh', 'consommation_wh',
    'unit_raw', 'interval_length', 'interval_readings', 'total_readings',
  ])
})
