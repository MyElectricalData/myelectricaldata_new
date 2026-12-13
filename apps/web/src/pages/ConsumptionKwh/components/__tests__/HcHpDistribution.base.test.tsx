import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { HcHpDistribution } from '../HcHpDistribution'

vi.mock('recharts', () => ({
  PieChart: ({ children }: any) => <div>{children}</div>,
  Pie: ({ children }: any) => <div>{children}</div>,
  Cell: () => null,
  Tooltip: () => null,
}))

// MED-231 (#274) : le ratio HC/HP s'affiche aussi pour un PDL en Base qui a des plages HC, comme en V1,
// avec la mention qu'il s'agit d'une estimation (le PDL n'est pas en HC/HP).
const hcHpByYear = [{
  year: '2025',
  periodLabel: '2025',
  startDate: new Date('2025-01-01T00:00:00.000Z'),
  endDate: new Date('2025-12-31T00:00:00.000Z'),
  hcKwh: 100,
  hpKwh: 200,
  totalKwh: 300,
}]
const ESTIMATION = /estimation si vous passiez en HC\/HP/i

const renderWith = (details: any) =>
  render(<HcHpDistribution hcHpByYear={hcHpByYear as any} selectedPDLDetails={details} />)

describe('HcHpDistribution : PDL en Base (MED-231)', () => {
  it('affiche le ratio HC/HP et la mention d estimation pour un PDL en Base avec plages HC', () => {
    renderWith({ pricing_option: 'BASE', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
    expect(screen.getByText(/33,3\s?%|33\.3%/)).toBeTruthy()
    expect(screen.getByText(ESTIMATION)).toBeTruthy()
  })

  it('reste masqué pour un PDL en Base sans plages HC', () => {
    const { container } = renderWith({ pricing_option: 'BASE', offpeak_hours: null })
    expect(container.firstChild).toBeNull()
  })

  it('ne montre pas la mention d estimation pour un PDL réellement en HC/HP', () => {
    renderWith({ pricing_option: 'HC/HP', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
})
