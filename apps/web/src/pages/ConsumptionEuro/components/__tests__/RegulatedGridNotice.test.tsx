import type { ComponentType } from 'react'
import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import type { YearlyCost } from '../../types/euro.types'

const modules = import.meta.glob<{ RegulatedGridNotice: ComponentType<{ yearlyCosts: YearlyCost[] }> }>(
  '../RegulatedGridNotice.tsx', { eager: true },
)
const period: YearlyCost = {
  year: '2024', periodLabel: '2024', days: 10, months: [], totalKwh: 10, hcKwh: 0, hpKwh: 10,
  totalCost: 3, consumptionCost: 2, subscriptionCost: 1, hcCost: 0, hpCost: 2,
  avgDailyCost: 0.3, avgMonthlyCost: 9, avgMonthlyKwh: 30,
}
const previous = {
  ...period, year: '2023', periodLabel: '2023', unknownGridDays: 2,
  unknownGridFirstDay: '2023-06-10', unknownGridLastDay: '2023-06-13',
}
function notice(...yearlyCosts: YearlyCost[]) {
  const Notice = modules['../RegulatedGridNotice.tsx']?.RegulatedGridNotice
  expect(Notice, 'Le composant RegulatedGridNotice doit être exporté').toBeDefined()
  return render(<Notice yearlyCosts={yearlyCosts} />).container
}

describe('Avis sur les jours sans grille connue', () => {
  it('reste invisible pour des compteurs nuls ou absents', () => {
    const zero = { ...previous, unknownGridDays: 0 }
    expect(notice(period, zero)).toBeEmptyDOMElement()
  })
  it('nomme uniquement la période précédente si elle seule comporte des jours inconnus', () => {
    const element = notice(period, previous)
    expect(element).not.toHaveTextContent(/période courante/i)
    expect(element).toHaveTextContent(/période précédente/i)
    expect(element).toHaveTextContent(/2 jours sans grille connue/i)
    expect(element).toHaveTextContent('10 juin 2023')
    expect(element).toHaveTextContent('13 juin 2023')
  })
  it('distingue les deux périodes et accorde jour au singulier', () => {
    const one = { ...period, unknownGridDays: 1, unknownGridFirstDay: '2024-08-03', unknownGridLastDay: '2024-08-03' }
    const element = notice(one, previous)
    expect(element).toHaveTextContent(/période courante/i)
    expect(element).toHaveTextContent(/1 jour sans grille connue/i)
    expect(element).toHaveTextContent('3 août 2024')
    expect(element).toHaveTextContent(/période précédente/i)
    expect(element).toHaveTextContent(/2 jours sans grille connue/i)
  })
})
