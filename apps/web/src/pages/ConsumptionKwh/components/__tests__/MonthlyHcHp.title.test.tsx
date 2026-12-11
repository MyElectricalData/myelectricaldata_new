import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MonthlyHcHp } from '../MonthlyHcHp'

vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
    BarChart: ({ children }: any) => <div>{children}</div>,
    Bar: Nothing,
    XAxis: Nothing,
    YAxis: Nothing,
    CartesianGrid: Nothing,
    Tooltip: Nothing,
    Legend: Nothing,
    ReferenceArea: Nothing,
  }
})

const selectedPDLDetails = { offpeak_hours: ['22:00-06:00'], pricing_option: 'HC_HP' }
const period = (year: string, start: string, end: string, totalDays: number) => ({
  year,
  startDate: new Date(`${start}T00:00:00.000Z`),
  endDate: new Date(`${end}T00:00:00.000Z`),
  months: Array.from({ length: 12 }, (_, index) => ({
    month: `Mois ${index + 1}`,
    monthKey: `${start.slice(0, 4)}-${String(index + 1).padStart(2, '0')}`,
    hcKwh: 100,
    hpKwh: 200,
    totalKwh: 300,
  })),
  dataAvailable: totalDays,
  totalDays,
})
const normalize = (text: string | null) => (text ?? '').replace(/\s+/g, ' ').trim()

function renderTabs(periods: ReturnType<typeof period>[]) {
  render(<MonthlyHcHp monthlyHcHpByYear={periods} selectedPDLDetails={selectedPDLDetails} isDarkMode={false} />)
  return screen.getAllByRole('button')
    .filter(button => !['Export JSON', 'Réinitialiser'].includes(normalize(button.textContent)))
    .map(button => normalize(button.textContent))
}

describe('MonthlyHcHp : libellés des périodes (MED-207)', () => {
  it('affiche les libellés et les dates de deux années calendaires', () => {
    const tabs = renderTabs([
      period('2026', '2026-01-01', '2026-12-03', 337),
      period('2025', '2025-01-01', '2025-12-31', 365),
    ])
    expect(tabs).toHaveLength(2)
    expect(tabs[0]).toMatch(/^2026/)
    expect(tabs[0]).toContain('01/01/2026 → 03/12/2026')
    expect(tabs[0]).not.toContain('2026-2026')
    expect(tabs[1]).toMatch(/^2025/)
    expect(tabs[1]).toContain('01/01/2025 → 31/12/2025')
    expect(tabs[1]).not.toContain('2025-2025')
    tabs.forEach(tab => {
      expect(tab).not.toContain('12 mois')
      expect(tab).not.toContain('En cours')
    })
  })

  it('affiche les libellés et les dates de deux périodes personnalisées', () => {
    const tabs = renderTabs([
      period('2026-2027', '2026-10-13', '2026-12-03', 52),
      period('2025-2026', '2025-10-13', '2026-10-12', 365),
    ])
    expect(tabs).toHaveLength(2)
    expect(tabs[0]).toMatch(/^2026-2027/)
    expect(tabs[0]).toContain('13/10/2026 → 03/12/2026')
    expect(tabs[1]).toMatch(/^2025-2026/)
    expect(tabs[1]).toContain('13/10/2025 → 12/10/2026')
    tabs.forEach(tab => {
      expect(tab).not.toContain('12 mois')
      expect(tab).not.toContain('En cours')
    })
  })

  it('affiche les libellés et les dates de deux fenêtres glissantes', () => {
    const tabs = renderTabs([
      period('2026', '2025-11-05', '2026-11-04', 365),
      period('2025', '2024-11-05', '2025-11-04', 365),
    ])
    expect(tabs).toHaveLength(2)
    expect(tabs[0]).toMatch(/^2026/)
    expect(tabs[0]).toContain('05/11/2025 → 04/11/2026')
    expect(tabs[1]).toMatch(/^2025/)
    expect(tabs[1]).toContain('05/11/2024 → 04/11/2025')
    tabs.forEach(tab => expect(tab).not.toContain('12 mois'))
  })

  it('conserve les seuls libellés pour trois années calendaires', () => {
    expect(renderTabs([
      period('2026', '2026-01-01', '2026-12-03', 337),
      period('2025', '2025-01-01', '2025-12-31', 365),
      period('2024', '2024-01-01', '2024-12-31', 366),
    ])).toEqual(['2026', '2025', '2024'])
  })
})
