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

// MED-231 (#274) : HC/HP par mois visible pour un PDL en Base qui a des plages HC, avec mention d'estimation.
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

describe('MonthlyHcHp : PDL en Base (MED-231)', () => {
  it('affiche le graphique et la mention d estimation pour un PDL en Base avec plages HC', () => {
    renderWith({ pricing_option: 'BASE', offpeak_hours: ['22:00-06:00'] })
    expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
    expect(screen.getByText(ESTIMATION)).toBeTruthy()
  })

  it('reste masqué pour un PDL en Base sans plages HC', () => {
    const { container } = renderWith({ pricing_option: 'BASE', offpeak_hours: null })
    expect(container.firstChild).toBeNull()
  })

  // Revue MED-231 : sans plage lisible, le calcul retombe sur 22h-6h ; la mention « plages renseignées » serait fausse
  it.each([
    ['liste vide', { ranges: [] }],
    ['chaîne de contrat illisible', { default: 'illisible' }],
  ])('reste masqué pour un PDL en Base sans plage HC lisible (%s)', (_label, offpeak_hours) => {
    const { container } = renderWith({ pricing_option: 'BASE', offpeak_hours })
    expect(container.firstChild).toBeNull()
  })

  it('ne montre pas la mention d estimation pour un PDL réellement en HC/HP', () => {
    renderWith({ pricing_option: 'HC_HP', offpeak_hours: ['22:00-06:00'] })
    expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
})

describe('MonthlyHcHp : offre choisie sur une option BASE (MED-293, #294)', () => {
  it.each([['TEMPO', true], ['HC_HP', false]])('offre %s : répartition réelle, sans mention d estimation', (offer_type, tempo) => {
    render(<MonthlyHcHp monthlyHcHpByYear={monthlyHcHpByYear as any} isDarkMode={false} selectedPDLDetails={{ pricing_option: 'BASE', offpeak_hours: { ranges: ['23:00-07:00'] } } as any} selectedOffer={{ offer_type }} />)
    expect(screen.getByText('Consommation HC/HP par mois')).toBeTruthy()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
    expect(screen.queryAllByText(/heures creuses de l'offre Tempo choisie/)).toHaveLength(tempo ? 1 : 0)
  })
})
