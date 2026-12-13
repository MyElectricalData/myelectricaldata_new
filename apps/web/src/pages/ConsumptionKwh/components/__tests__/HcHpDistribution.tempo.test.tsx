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

const renderWith = (details: any) =>
  render(<HcHpDistribution hcHpByYear={hcHpByYear as any} selectedPDLDetails={details} />)

describe('HcHpDistribution : repli Tempo (MED-236)', () => {
  // MED-236 (#274) : afficher la mention uniquement pour le repli Tempo.
  it.each([['null', null], ['plages vides', { ranges: [] }]])(
    'affiche la répartition et la mention Tempo pour %s', (_label, offpeak_hours) => {
      renderWith({ pricing_option: 'TEMPO', offpeak_hours })
      expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
      expect(screen.getByText(/heures creuses Tempo par défaut/i)).toBeTruthy()
      expect(screen.queryByText(ESTIMATION)).toBeNull()
    },
  )
  it('affiche la plage renseignée sans mention de repli ni estimation Base', () => {
    renderWith({ pricing_option: 'TEMPO', offpeak_hours: { ranges: ['23:00-07:00'] } })
    expect(screen.getByText('Répartition HC/HP par année')).toBeTruthy()
    expect(screen.queryByText(/heures creuses Tempo par défaut/i)).toBeNull()
    expect(screen.queryByText(ESTIMATION)).toBeNull()
  })
  it('reste masqué en HC_HP sans plage', () => {
    const { container } = renderWith({ pricing_option: 'HC_HP', offpeak_hours: null })
    expect(container.firstChild).toBeNull()
  })
})
