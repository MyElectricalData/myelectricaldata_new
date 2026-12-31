import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, renderHook, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import type { PDL } from '@/types/api'
import { useDatePreferencesStore, type DatePreset } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../../hooks/useConsumptionEuroCalcs'
import { EuroMonthlyBreakdown } from '../EuroMonthlyBreakdown'
import { EuroYearlyChart } from '../EuroYearlyChart'

type Row = { month: string } & Record<string, unknown>
type Series = { dataKey: string; name: string }
type Formatter = (value: number, name: string, item: Series & { value: number; payload: Row }) => string | string[]
type Chart = { data: Row[]; series: Series[]; formatter?: Formatter }

// Sous jsdom, chaque graphique conserve ses séries et sa propre infobulle.
const { area, bar } = vi.hoisted(() => {
  const chart = (): Chart => ({ data: [], series: [] })
  return { area: chart(), bar: chart() }
})

vi.mock('recharts', async () => {
  const { createContext, useContext } = await import('react')
  const Current = createContext<Chart>(area)
  const chart = (target: Chart) => function ChartMock({ data, children }: { data: Row[]; children: ReactNode }) {
    target.data = data
    target.series = []
    target.formatter = undefined
    return <Current.Provider value={target}>{children}</Current.Provider>
  }
  function SeriesMock({ dataKey, name = dataKey }: Series) {
    useContext(Current).series.push({ dataKey, name })
    return null
  }
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: { children: ReactNode }) => <>{children}</>,
    AreaChart: chart(area), BarChart: chart(bar), Area: SeriesMock, Bar: SeriesMock,
    XAxis: Nothing, YAxis: Nothing, CartesianGrid: Nothing,
    Tooltip({ formatter }: { formatter: Formatter }) {
      useContext(Current).formatter = formatter
      return null
    },
  }
})

const original = useDatePreferencesStore.getState()
afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate })
})

const base: EnergyOffer = {
  id: 'base', provider_id: 'p', name: 'Base', offer_type: 'BASE', base_price: 0.2, subscription_price: 0,
}
const hcHp: EnergyOffer = {
  id: 'hc', provider_id: 'p', name: 'HC HP', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2, subscription_price: 15.5,
}
const pdl = { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL

function renderCharts(preset: DatePreset, last: string, selectedOffer = base) {
  useDatePreferencesStore.setState({ preset, customDate: { day: 13, month: 10 } })
  const end = new Date(last)
  const start = new Date(last)
  start.setUTCFullYear(end.getUTCFullYear() - 2)
  const readings = []
  for (let t = start.getTime() + 86400000; t <= end.getTime(); t += 86400000) {
    const day = new Date(t).toISOString().slice(0, 10)
    if (selectedOffer.offer_type === 'BASE') {
      // Cinq kWh à midi, soit un euro par jour couvert.
      readings.push({ date: `${day}T12:00:00`, value: 5000 })
    } else if (day !== '2024-12-30' && day !== '2026-12-01') {
      const n = Number(day.slice(-2))
      readings.push({ date: `${day}T03:00:00`, value: 100 * n }, { date: `${day}T12:00:00`, value: 500 + 200 * n })
    }
  }

  const client = new QueryClient()
  const data = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  client.setQueryData(['consumptionDetail', 'pdl'], { data })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: 'pdl', selectedPDLDetails: pdl, selectedOffer, hcHpCalculationTrigger: 0,
  }), { wrapper })
  const { yearlyCosts } = result.current
  expect(yearlyCosts).toHaveLength(2)
  const monthly = render(<EuroMonthlyBreakdown yearlyCosts={yearlyCosts} isDarkMode={false} />).container
  const yearly = render(<EuroYearlyChart yearlyCosts={yearlyCosts} isDarkMode={false} />).container
  return { yearlyCosts, keys: yearlyCosts.map(y => y.year), monthly, yearly }
}

const months = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']
const december = ['déc. 2025 / 2024', ...months.slice(0, 11), 'déc. 2026 / 2025']
const fullYear = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
const value = (row: Row, key: string) => Number(row[key] ?? 0)
const detailKeys = (year: string) => [`${year}_HC`, `${year}_HP`, `${year}_Abo`]
const showDetail = () => fireEvent.click(screen.getByRole('checkbox', { name: 'Voir détail HC/HP' }))

function expectChart(chart: Chart, keys: string[], labels: string[], amounts: number[][]) {
  expect(chart.series.map(s => s.dataKey).sort()).toEqual([...keys].sort())
  expect(new Set(chart.data.map(row => row.month)).size).toBe(labels.length)
  expect(chart.data.map(row => row.month)).toEqual(labels)
  keys.forEach((key, i) => expect(chart.data.map(row => value(row, key)), key).toEqual(amounts[i]))
}

function tooltip(chart: Chart, row: Row, key: string) {
  expect(row).toBeDefined()
  const series = chart.series.find(s => s.dataKey === key)
  expect(series).toBeDefined()
  expect(chart.formatter).toBeTypeOf('function')
  const amount = value(row, key)
  const result = chart.formatter!(amount, series!.name, { ...series!, value: amount, payload: row })
  return [result].flat().join(' ').replace(/\s+/g, ' ')
}

function expectTooltip(chart: Chart, row: Row, key: string, month: string, days: number) {
  const text = tooltip(chart, row, key)
  expect(text, key).toContain(month)
  expect(text, key).toMatch(new RegExp(`\\b${days} jour${days === 1 ? '' : 's'}\\b`))
}

function euros(cell: HTMLTableCellElement) {
  expect(cell).toHaveTextContent('€')
  return Number(cell.textContent?.replace(/[\s€]/g, '').replace(',', '.'))
}

function expectTable(container: HTMLElement, labels: string[], amounts: number[][]) {
  const rows = Array.from(container.querySelectorAll<HTMLTableRowElement>('tbody tr'))
  expect(rows.map(row => row.cells[0].textContent)).toEqual(labels)
  amounts.forEach((values, i) => expect(rows.map(row => euros(row.cells[i + 1]))).toEqual(values))
}

const decemberTips = [
  ['déc. 2025', 'déc. 2024'],
  ['janv. 2026', 'janv. 2025'],
  ['déc. 2026', 'déc. 2025'],
]
const windows = [
  {
    preset: 'rolling', last: '2026-12-29', labels: december, tips: decemberTips,
    amounts: [
      [2, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 29],
      [2, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 29],
    ],
  },
  {
    preset: 'rolling', last: '2026-12-14', labels: december, tips: decemberTips,
    amounts: [
      [17, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 14],
      [17, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 14],
    ],
  },
  {
    preset: 'rolling', last: '2025-02-28',
    labels: ['févr. 2024', ...months.slice(2), 'Janvier', 'févr. 2025 / 2024'],
    tips: [['févr. 2024', null], ['mars 2024', 'mars 2023'], ['févr. 2025', 'févr. 2024']],
    amounts: [
      [1, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31, 31, 28],
      [0, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31, 31, 28],
    ],
  },
  {
    preset: 'custom', last: '2026-12-29',
    labels: ['oct. 2026 / 2025', 'Novembre', 'Décembre', ...months.slice(0, 9), 'oct. 2026'],
    tips: [['oct. 2026', 'oct. 2025'], ['nov. 2026', 'nov. 2025'], [null, 'oct. 2026']],
    amounts: [
      [19, 30, 29, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
      [19, 30, 31, 31, 28, 31, 30, 31, 30, 31, 31, 30, 12],
    ],
  },
] satisfies Array<{
  preset: DatePreset
  last: string
  labels: string[]
  tips: (string | null)[][]
  amounts: number[][]
}>

describe.each(windows)('$preset au $last', ({ preset, last, labels, amounts, tips }) => {
  it.each(['courbe', 'barres'])('%s : aligne les 13 mois à un an d’écart', mode => {
    const { keys } = renderCharts(preset, last)
    expectChart(mode === 'courbe' ? area : bar, keys, labels, amounts)
  })

  it.each(['simple', 'détail HC/HP'])('tableau %s : reprend les 13 mois et leurs montants', mode => {
    const { yearly } = renderCharts(preset, last)
    if (mode === 'détail HC/HP') showDetail()
    expectTable(yearly, labels, amounts)
  })

  it.each(['courbe', 'barres', 'détail HC/HP'])('%s : mois réel et jours couverts dans les infobulles', mode => {
    const { keys } = renderCharts(preset, last)
    const chart = mode === 'courbe' ? area : bar
    const detail = mode === 'détail HC/HP'
    if (detail) showDetail()

    // Les deux extrémités et le premier mois simple, même si une période démarre plus tard.
    tips.forEach((pair, i) => {
      const index = [0, 1, 12][i]
      const row = chart.data[index]
      pair.forEach((month, j) => {
        if (!month) return
        const series = detail ? detailKeys(keys[j]) : [keys[j]]
        for (const key of series) expectTooltip(chart, row, key, month, amounts[j][index])
      })
    })
  })
})

describe('Année glissante avec abonnement et relevés irréguliers', () => {
  it('conserve le total de chaque période sur la courbe, les barres et le détail mensuel', () => {
    const { yearlyCosts, monthly } = renderCharts('rolling', '2026-12-29', hcHp)
    // Totaux relevés avant le correctif : la répartition en deux points ne doit rien y changer.
    expect(yearlyCosts.map(y => Number(y.totalCost.toFixed(2)))).toEqual([508.75, 507.3])
    yearlyCosts.forEach(({ year, months, totalCost, periodLabel }, i) => {
      for (const chart of [area, bar]) {
        expect.soft(chart.data.reduce((sum, row) => sum + value(row, year), 0)).toBeCloseTo(totalCost, 2)
      }
      expect(months.reduce((sum, month) => sum + month.totalCost, 0)).toBeCloseTo(totalCost, 2)
      if (i > 0) fireEvent.click(within(monthly).getByText(periodLabel))
      const table = within(monthly).getByRole('columnheader', { name: 'Mois' }).closest('table')!
      const rows = Array.from(table.tBodies[0].rows)
      expect(rows).toHaveLength(13)
      expect(rows.reduce((sum, row) => sum + euros(row.cells[6]), 0)).toBeCloseTo(totalCost, 2)
    })

    showDetail()
    for (const { year, totalCost, hcCost, hpCost, subscriptionCost } of yearlyCosts) {
      const sums = detailKeys(year).map(key => bar.data.reduce((sum, row) => sum + value(row, key), 0))
      sums.forEach((sum, i) => {
        expect(sum).toBeGreaterThan(0)
        expect(sum).toBeCloseTo([hcCost, hpCost, subscriptionCost][i], 2)
      })
      expect(sums.reduce((sum, cost) => sum + cost, 0)).toBeCloseTo(totalCost, 2)
    }
  })

  it('sépare les deux décembre pour les barres HC, HP et abonnement', () => {
    const { yearlyCosts, keys } = renderCharts('rolling', '2026-12-29', hcHp)
    showDetail()
    const amounts = yearlyCosts.flatMap(({ months }) => [
      months.map(m => m.hcCost), months.map(m => m.hpCost), months.map(m => m.subscriptionCost),
    ])
    expectChart(bar, keys.flatMap(detailKeys), december, amounts)
  })

  it.each(['courbe', 'barres', 'détail HC/HP'])('%s : décompte les jours manquants de chaque série', mode => {
    const { keys } = renderCharts('rolling', '2026-12-29', hcHp)
    const chart = mode === 'courbe' ? area : bar
    const detail = mode === 'détail HC/HP'
    if (detail) showDetail()
    keys.forEach((year, i) => {
      for (const key of detail ? detailKeys(year) : [year]) {
        expectTooltip(chart, chart.data[0], key, decemberTips[0][i], [2, 1][i])
        expectTooltip(chart, chart.data[12], key, decemberTips[2][i], [28, 29][i])
      }
    })
  })
})

describe('Périodes sans mois double', () => {
  it.each([
    { preset: 'tempo', last: '2026-12-29', current: [0, 0, 0, 0, 0, 0, 0, 0, 30, 31, 30, 29] },
    { preset: 'calendar', last: '2026-12-29', current: [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 29] },
    { preset: 'rolling', last: '2026-12-31', current: fullYear },
  ] as const)('$preset au $last : conserve les douze mois et les infobulles', ({ preset, last, current }) => {
    const { keys, yearly } = renderCharts(preset, last)
    const amounts = [[...current], fullYear]
    expectChart(area, keys, months, amounts)
    expectChart(bar, keys, months, amounts)
    expectTable(yearly, months, amounts)
    keys.forEach((year, i) => {
      expect(tooltip(area, area.data[11], year)).toBe(`${amounts[i][11]},00 € ${year}`)
      expect(tooltip(bar, bar.data[11], year)).toBe(`${amounts[i][11]} € ${year}`)
    })
    showDetail()
    expectTable(yearly, months, amounts)
    keys.forEach((year, i) => {
      expect(tooltip(bar, bar.data[11], `${year}_HP`)).toBe(`${amounts[i][11]} € ${year} HP`)
    })
  })
})
