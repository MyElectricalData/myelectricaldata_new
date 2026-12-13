import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { HcHpDistribution } from '../HcHpDistribution'

vi.mock('recharts', () => ({
  PieChart: ({ children }: any) => <div>{children}</div>,
  Pie: ({ children }: any) => <div>{children}</div>,
  Cell: () => null,
  Tooltip: () => null,
}))

// MED-236 (#274) : répartition annuelle pour un PDL en Tempo.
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

const zen = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_schedules: null }
const renderWith = (details: any, offer?: any) => render(<HcHpDistribution hcHpByYear={hcHpByYear as any} selectedPDLDetails={details} selectedOffer={offer} />)
const assertZen = () => {
  expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
  expect(screen.getByText(/Option Flex/i)).toBeTruthy()
  expect(screen.getByText(/13h-18h/i)).toBeTruthy()
}
describe('HcHpDistribution : Zen Flex', () => {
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

describe('mention Zen Flex : plages réellement appliquées (revue MED-237)', () => {
  it('cite les horaires lisibles de l’offre, pas la grille par défaut', () => {
    renderWith({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }, { ...zen, hc_schedules: { monday: '23:00-07:00' } })
    expect(screen.getByText(/23h-7h/)).toBeTruthy()
    expect(screen.queryByText(/13h-18h/)).toBeNull()
  })
})
