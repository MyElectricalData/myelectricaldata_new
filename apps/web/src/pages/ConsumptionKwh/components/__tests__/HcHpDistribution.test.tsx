import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { HcHpDistribution } from '../HcHpDistribution'

vi.mock('recharts', () => ({
  PieChart: ({ children }: any) => <div>{children}</div>,
  Pie: ({ children }: any) => <div>{children}</div>,
  Cell: () => null,
  Tooltip: () => null,
}))

const selectedPDLDetails = { offpeak_hours: { ranges: ['22:00-06:00'] }, pricing_option: 'HC/HP' }
const period = (year: string, periodLabel: string, start: string, end: string) => ({
  year,
  periodLabel,
  startDate: new Date(`${start}T00:00:00.000Z`),
  endDate: new Date(`${end}T00:00:00.000Z`),
  hcKwh: 100,
  hpKwh: 200,
  totalKwh: 300,
})
const customPeriods = [
  period('13 oct. 2026 - 3 déc. 2026', '2026-2027', '2026-10-13', '2026-12-03'),
  period('13 oct. 2025 - 12 oct. 2026', '2025-2026', '2025-10-13', '2026-10-12'),
  period('13 oct. 2024 - 12 oct. 2025', '2024-2025', '2024-10-13', '2025-10-12'),
]
const normalize = (text: string | null) => (text ?? '').replace(/\s+/g, ' ').trim()

function renderTabs(periods: typeof customPeriods) {
  render(<HcHpDistribution hcHpByYear={periods as any} selectedPDLDetails={selectedPDLDetails} />)
  return screen.getAllByRole('button')
    .filter(button => normalize(button.textContent) !== 'Export JSON' && button.title !== 'Export période')
    .map(button => normalize(button.textContent))
}

describe('HcHpDistribution : libellés des périodes (MED-184)', () => {
  it('affiche les libellés de trois périodes personnalisées', () => {
    expect(renderTabs(customPeriods)).toEqual(['2026-2027', '2025-2026', '2024-2025'])
  })

  it('affiche le libellé et les dates de deux périodes personnalisées', () => {
    const tabs = renderTabs(customPeriods.slice(1))
    expect(tabs).toHaveLength(2)
    // Titre = libellé de la période, pas « 12 mois (2025-2026) »
    expect(tabs[0].startsWith('2025-2026')).toBe(true)
    expect(tabs[0]).toContain('13/10/2025 → 12/10/2026')
    tabs.forEach(tab => expect(tab).not.toContain('12 mois'))
  })

  it('affiche le libellé et les dates de deux années calendaires', () => {
    const tabs = renderTabs([
      period('2026', '2026', '2026-01-01', '2026-12-03'),
      period('2025', '2025', '2025-01-01', '2025-12-31'),
    ])
    expect(tabs).toHaveLength(2)
    expect(tabs[0].startsWith('2026')).toBe(true)
    expect(tabs[0]).toContain('01/01/2026 → 03/12/2026')
    expect(tabs[0]).not.toContain('12 mois')
    expect(tabs[0]).not.toContain('2026-2026')
  })
})
