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

const zen = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_schedules: null }
const renderWith = (details: any, offer?: any) => render(<MonthlyHcHp monthlyHcHpByYear={monthlyHcHpByYear} selectedPDLDetails={details} selectedOffer={offer} isDarkMode={false} />)
const assertZen = () => {
  expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
  expect(screen.getByText(/Option Flex/i)).toBeTruthy()
  expect(screen.getByText(/13h-18h/i)).toBeTruthy()
}
describe('MonthlyHcHp : Zen Flex', () => {
  it('affiche la répartition HC_HP sans plage et la mention EDF', () => {
    renderWith({ pricing_option: 'HC_HP', offpeak_hours: null }, zen)
    assertZen()
  })
  it('affiche Zen Flex en BASE sans estimation', () => {
    renderWith({ pricing_option: 'BASE', offpeak_hours: null }, zen)
    assertZen()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
  it('privilégie la mention Zen Flex au repli Tempo', () => {
    renderWith({ pricing_option: 'TEMPO', offpeak_hours: null }, zen)
    assertZen()
    expect(screen.queryByText(/heures creuses Tempo par défaut/i)).toBeNull()
  })
  it.each([undefined, { offer_type: 'BASE' }])('conserve le comportement sans Zen Flex : %j', offer => {
    const { unmount, container } = renderWith({ pricing_option: 'HC_HP', offpeak_hours: null }, offer)
    expect(container.firstChild).toBeNull()
    unmount()
    const base = renderWith({ pricing_option: 'BASE', offpeak_hours: { ranges: ['22:00-06:00'] } }, offer)
    expect(screen.getByText(ESTIMATION)).toBeTruthy()
    expect(screen.queryByText(/Option Flex/i)).toBeNull()
    base.unmount()
    renderWith({ pricing_option: 'TEMPO', offpeak_hours: null }, offer)
    expect(screen.getByText(/heures creuses Tempo par défaut/i)).toBeTruthy()
    expect(screen.queryByText(/Option Flex/i)).toBeNull()
  })
})
