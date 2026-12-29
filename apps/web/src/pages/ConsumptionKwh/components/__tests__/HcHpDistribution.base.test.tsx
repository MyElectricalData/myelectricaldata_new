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

  // Revue MED-231 : sans plage lisible, le calcul retombe sur 22h-6h ; la mention « plages renseignées » serait fausse
  it.each([
    ['liste vide', { ranges: [] }],
    ['chaîne de contrat illisible', { default: 'illisible' }],
  ])('reste masqué pour un PDL en Base sans plage HC lisible (%s)', (_label, offpeak_hours) => {
    const { container } = renderWith({ pricing_option: 'BASE', offpeak_hours })
    expect(container.firstChild).toBeNull()
  })

  it('reste affiché pour un PDL en Base qui n a que des plages HC saisonnières', () => {
    renderWith({ pricing_option: 'BASE', offpeak_hours: { ranges: [], seasons: { summer: ['13:00-15:00'], winter: ['02:00-07:00'] } } })
    expect(screen.getByText(ESTIMATION)).toBeTruthy()
  })

  // MED-230 (#268) : des jours cochés entièrement HC sans aucune plage sont des heures creuses lisibles
  // (les exports les ventilent en HC pour ces jours, HP le reste du temps)
  it('reste affiché pour un PDL en Base qui n a que des jours entièrement HC', () => {
    renderWith({ pricing_option: 'BASE', offpeak_hours: { ranges: [], full_offpeak_weekdays: [5, 6] } })
    expect(screen.getByText(ESTIMATION)).toBeTruthy()
  })

  it('reste masqué pour un PDL en Base dont la liste de jours entièrement HC est vide', () => {
    const { container } = renderWith({ pricing_option: 'BASE', offpeak_hours: { ranges: [], full_offpeak_weekdays: [] } })
    expect(container.firstChild).toBeNull()
  })

  it('ne montre pas la mention d estimation pour un PDL réellement en HC/HP', () => {
    renderWith({ pricing_option: 'HC/HP', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
})

describe('HcHpDistribution : offre choisie sur une option BASE (MED-293, #294)', () => {
  it.each([['TEMPO', true], ['HC_HP', false]])('offre %s : répartition réelle, sans mention d estimation', (offer_type, tempo) => {
    render(<HcHpDistribution hcHpByYear={hcHpByYear as any} selectedPDLDetails={{ pricing_option: 'BASE', offpeak_hours: { ranges: ['23:00-07:00'] } } as any} selectedOffer={{ offer_type }} />)
    expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
    expect(screen.queryAllByText(/heures creuses de l'offre Tempo choisie/)).toHaveLength(tempo ? 1 : 0)
  })
})
