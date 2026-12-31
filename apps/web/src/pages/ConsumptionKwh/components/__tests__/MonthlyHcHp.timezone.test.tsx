import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MonthlyHcHp } from '../MonthlyHcHp'

declare const process: { env: { TZ?: string } }
const chart = vi.hoisted(() => ({ data: [] as Array<Record<string, unknown>> }))

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  BarChart: ({ data }: { data: typeof chart.data }) => {
    chart.data = data
    return null
  },
  Bar: () => null,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  Tooltip: () => null,
  Legend: () => null,
  ReferenceArea: () => null,
}))

// Deux fenêtres de 365 jours, de mars à février inclus.
function rollingWindow(start: string) {
  const startDate = new Date(start + 'T00:00:00Z')
  const year = startDate.getUTCFullYear()
  const months = Array.from({ length: 12 }, (_, i) => {
    const date = new Date(Date.UTC(year, 2 + i, 1))
    const monthKey = date.toISOString().slice(0, 7)
    const month = date.toLocaleDateString('fr-FR', { month: 'short', year: 'numeric', timeZone: 'UTC' })
    return { monthKey, month, hcKwh: 10 + i, hpKwh: 20, totalKwh: 30 + i }
  })
  return {
    year: String(year + 1),
    startDate,
    endDate: new Date(Date.UTC(year + 1, 2, 0)),
    totalDays: 365,
    months,
  }
}

describe('MonthlyHcHp, rang des mois en UTC', () => {
  let originalTZ: string | undefined
  beforeEach(() => {
    originalTZ = process.env.TZ
    chart.data = []
  })
  afterEach(() => {
    if (originalTZ === undefined) delete process.env.TZ
    else process.env.TZ = originalTZ
  })

  it.each(['America/New_York', 'Europe/Paris'])('aligne mars 2023 et mars 2024 depuis %s', tz => {
    process.env.TZ = tz
    const windows = [rollingWindow('2024-03-01'), rollingWindow('2023-03-02')]
    render(<MonthlyHcHp
      monthlyHcHpByYear={windows}
      selectedPDLDetails={{ pricing_option: 'HC_HP', offpeak_hours: ['22:00-06:00'] }}
      isDarkMode={false}
    />)
    fireEvent.click(screen.getByRole('button', { name: /02\/03\/2023/ }))

    // Les séries portent l'année de fin de la fenêtre.
    const march = chart.data.find(row => row.label_2024 === 'mars 2023')
    expect(march).toMatchObject({ label_2024: 'mars 2023', label_2025: 'mars 2024' })
  })
})
