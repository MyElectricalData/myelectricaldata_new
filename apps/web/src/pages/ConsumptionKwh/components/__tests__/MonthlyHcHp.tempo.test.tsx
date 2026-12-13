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

// MED-236 (#274) : répartition mensuelle pour un PDL en Tempo.
const monthlyHcHpByYear = [{
  year: '2025',
  startDate: new Date('2025-01-01T00:00:00.000Z'),
  endDate: new Date('2025-12-31T00:00:00.000Z'),
  months: Array.from({ length: 12 }, (_, index) => ({
    month: `Mois ${index + 1}`,
    monthKey: `2025-${String(index + 1).padStart(2, '0')}`,
    hcKwh: 100,
    hpKwh: 200,
    totalKwh: 300,
  })),
  dataAvailable: 365,
  totalDays: 365,
}]
const ESTIMATION = /estimation si vous passiez en HC\/HP/i

const renderWith = (details: any) =>
  render(<MonthlyHcHp monthlyHcHpByYear={monthlyHcHpByYear} selectedPDLDetails={details} isDarkMode={false} />)

describe('MonthlyHcHp : repli Tempo (MED-236)', () => {
  // MED-236 (#274) : afficher la mention uniquement pour le repli Tempo.
  it.each([['null', null], ['plages vides', { ranges: [] }]])(
    'affiche la répartition et la mention Tempo pour %s', (_label, offpeak_hours) => {
      renderWith({ pricing_option: 'TEMPO', offpeak_hours })
      expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
      expect(screen.getByText(/heures creuses Tempo par défaut/i)).toBeTruthy()
      expect(screen.queryByText(ESTIMATION)).toBeNull()
    },
  )
  it('affiche la plage renseignée sans mention de repli ni estimation Base', () => {
    renderWith({ pricing_option: 'TEMPO', offpeak_hours: { ranges: ['23:00-07:00'] } })
    expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
    expect(screen.queryByText(/heures creuses Tempo par défaut/i)).toBeNull()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
  it('reste masqué en HC_HP sans plage', () => {
    const { container } = renderWith({ pricing_option: 'HC_HP', offpeak_hours: null })
    expect(container.firstChild).toBeNull()
  })
})
