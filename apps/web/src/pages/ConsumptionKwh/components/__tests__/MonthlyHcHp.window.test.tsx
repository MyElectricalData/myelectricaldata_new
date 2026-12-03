import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MonthlyHcHp } from '../MonthlyHcHp'

// recharts ne dessine rien sous jsdom : on capte les données et les séries que le composant lui confie
const chart = vi.hoisted(() => ({
  data: [] as Array<Record<string, any>>,
  bars: [] as Array<{ dataKey: string; name: string }>,
  tooltipFormatter: undefined as undefined | ((value: number, name: string, item: any) => string),
}))

vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
    BarChart: ({ data, children }: any) => {
      chart.data = data
      chart.bars = []
      return <div>{children}</div>
    },
    Bar: ({ dataKey, name }: any) => {
      chart.bars.push({ dataKey, name })
      return null
    },
    XAxis: Nothing,
    YAxis: Nothing,
    CartesianGrid: Nothing,
    Tooltip: ({ formatter }: any) => {
      chart.tooltipFormatter = formatter
      return null
    },
    Legend: Nothing,
    ReferenceArea: Nothing,
  }
})

// Même libellé que useConsumptionCalcs (monthlyHcHpByYear) : « nov. 2025 », « juil. 2026 »…
const label = (year: number, monthIndex: number) =>
  new Date(year, monthIndex, 1).toLocaleDateString('fr-FR', { month: 'short', year: 'numeric' })

/**
 * Fenêtre glissante d'un an qui finit le 4 d'un mois de novembre : elle contient DEUX novembre
 * (celui de l'année d'avant, presque entier, et celui de l'année de fin, partiel : 4 jours).
 * C'est la forme réelle de rollingYearPeriods, libellée par l'année de fin (« 2026 »).
 */
function rollingWindow(endYear: number, bigNovember: number, partialNovember: number, base: number) {
  const months = []
  for (let i = 0; i < 13; i++) {
    const monthIndex = (10 + i) % 12 // nov. … nov.
    const year = endYear - 1 + Math.floor((10 + i) / 12)
    const isFirst = i === 0
    const isLast = i === 12
    const hcKwh = isFirst ? bigNovember : isLast ? partialNovember : base + i
    const hpKwh = hcKwh * 2
    months.push({ month: label(year, monthIndex), hcKwh, hpKwh, totalKwh: hcKwh + hpKwh })
  }
  return {
    year: String(endYear),
    startDate: new Date(Date.UTC(endYear - 1, 10, 4, 0, 0, 0, 1)),
    endDate: new Date(Date.UTC(endYear, 10, 4)),
    months,
    dataAvailable: 365,
    totalDays: 365,
  }
}

const window2026 = rollingWindow(2026, 150, 5, 200)
const window2025 = rollingWindow(2025, 140, 7, 100)

const pdl = { offpeak_hours: ['22:00-06:00'], pricing_option: 'HC_HP' }

function renderChart(windows = [window2026, window2025]) {
  return render(<MonthlyHcHp monthlyHcHpByYear={windows} selectedPDLDetails={pdl} isDarkMode={false} />)
}

describe('MonthlyHcHp : fenêtre glissante à cheval sur deux années (issue #216)', () => {
  beforeEach(() => {
    chart.data = []
    chart.bars = []
    chart.tooltipFormatter = undefined
  })

  it('garde les 13 mois de la fenêtre, dans l ordre chronologique (juin et juil. pas en tête)', () => {
    renderChart()

    expect(chart.data).toHaveLength(13)
    expect(chart.data.map(row => row.hc_2026)).toEqual(window2026.months.map(m => m.hcKwh))
  })

  it('ne laisse pas nov. 2026 (partiel) écraser nov. 2025 : deux barres distinctes', () => {
    renderChart()

    const values = chart.data.map(row => row.hc_2026)
    expect(values[0]).toBe(150)
    expect(values[12]).toBe(5)
  })

  it('porte l année dans chaque libellé : décembre 2025 n est pas étiqueté 2026', () => {
    renderChart()

    const labels = chart.data.map(row => String(row.month))
    expect(new Set(labels).size).toBe(13)
    expect(labels[0]).toMatch(/nov/i)
    expect(labels[0]).toContain('2025')
    expect(labels[1]).toMatch(/d[ée]c/i)
    expect(labels[1]).toContain('2025')
    expect(labels[12]).toMatch(/nov/i)
    expect(labels[12]).toContain('2026')
  })

  it('compare deux fenêtres alignées par rang de mois : le 1er mois de l une face au 1er mois de l autre', () => {
    renderChart()
    fireEvent.click(screen.getByRole('button', { name: /2024-2025/ }))

    expect(chart.data).toHaveLength(13)
    expect(chart.bars.map(b => b.dataKey).sort()).toEqual(['hc_2025', 'hc_2026', 'hp_2025', 'hp_2026'])
    chart.data.forEach((row, rank) => {
      expect(row.hc_2026).toBe(window2026.months[rank].hcKwh)
      expect(row.hc_2025).toBe(window2025.months[rank].hcKwh)
    })
  })

  it('infobulle : en comparaison, chaque série donne son vrai mois (nov. 2024 pour la fenêtre ancienne)', () => {
    renderChart()
    fireEvent.click(screen.getByRole('button', { name: /2024-2025/ }))

    const row = chart.data[0]
    expect(row.label_2026).toBe(window2026.months[0].month)
    expect(row.label_2025).toBe(window2025.months[0].month)
    expect(row.label_2025).toContain('2024')
    const old = chart.tooltipFormatter!(140, 'HC 2025', { dataKey: 'hc_2025', payload: row })
    expect(old).toContain('2024')
    const recent = chart.tooltipFormatter!(150, 'HC 2026', { dataKey: 'hc_2026', payload: row })
    expect(recent).toContain('2025')
  })

  it('infobulle : une seule fenêtre, pas de mois répété dans la valeur', () => {
    renderChart([window2026])

    expect(chart.tooltipFormatter!(150, 'HC 2026', { dataKey: 'hc_2026', payload: chart.data[0] })).not.toContain('(')
  })

  it('aligne par mois calendaire (monthKey) quand une fenêtre n a pas de relevé un mois', () => {
    const withKeys = (w: ReturnType<typeof rollingWindow>, endYear: number) => ({
      ...w,
      months: w.months.map((m, i) => {
        const monthIndex = (10 + i) % 12
        const year = endYear - 1 + Math.floor((10 + i) / 12)
        return { ...m, monthKey: `${year}-${String(monthIndex + 1).padStart(2, '0')}` }
      }),
    })
    const recent = withKeys(window2026, 2026)
    // fenêtre ancienne sans relevé en janvier 2025 (rang 2) : le hook ne crée pas ce mois
    const older = withKeys(window2025, 2025)
    const olderWithGap = { ...older, months: older.months.filter((_, i) => i !== 2) }

    render(<MonthlyHcHp monthlyHcHpByYear={[recent, olderWithGap]} selectedPDLDetails={pdl} isDarkMode={false} />)
    fireEvent.click(screen.getByRole('button', { name: /2024-2025/ }))

    expect(chart.data).toHaveLength(13)
    expect(chart.data[2].hc_2025).toBeUndefined()
    expect(chart.data[2].hc_2026).toBe(recent.months[2].hcKwh)
    expect(chart.data[3].hc_2025).toBe(older.months[3].hcKwh)
    expect(chart.data[12].hc_2025).toBe(older.months[12].hcKwh)
  })
})
