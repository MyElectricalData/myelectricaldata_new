import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { EuroCostCards } from '../EuroCostCards'
import type { SelectedOfferWithProvider, YearlyCost } from '../../types/euro.types'

const offer: SelectedOfferWithProvider = {
  id: 'tempo', provider_id: 'edf', providerName: 'EDF', name: 'Tempo', offer_type: 'TEMPO',
  subscription_price: 30, tempo_blue_hc: 0.1, tempo_blue_hp: 0.2, tempo_white_hc: 0.3,
  tempo_white_hp: 0.4, tempo_red_hc: 1, tempo_red_hp: 2,
}

const current: YearlyCost = {
  year: '2025', periodLabel: '16 janv. 2024 - 15 janv. 2025', months: [], days: 10,
  totalKwh: 100, hcKwh: 0, hpKwh: 100, totalCost: 30, consumptionCost: 20,
  subscriptionCost: 10, hcCost: 0, hpCost: 20, avgDailyCost: 3, avgMonthlyCost: 90, avgMonthlyKwh: 300,
}
const previous = { ...current, year: '2024', periodLabel: '16 janv. 2023 - 15 janv. 2024' }

function renderCards(...periods: YearlyCost[]) {
  return render(<EuroCostCards yearlyCosts={periods} selectedOffer={offer} isLoading={false} />).container
}

describe('EuroCostCards : jours sans couleur Tempo', () => {
  it('explique l’écart avec la page Consommation kWh et indique les dates exclues', () => {
    const { textContent } = renderCards({
      ...current, tempoUncoloredDays: 3, tempoUncoloredFirstDay: '2024-06-10', tempoUncoloredLastDay: '2024-06-12',
    })
    expect(textContent).toMatch(/3 jours sans couleur Tempo/)
    expect(textContent).toMatch(/10 juin 2024/)
    expect(textContent).toMatch(/12 juin 2024/)
    expect(textContent).toMatch(/exclus des euros et des kWh/)
    expect(textContent).toMatch(/Consommation kWh/)
  })

  it('accorde au singulier pour un seul jour exclu', () => {
    const { textContent } = renderCards({
      ...current, tempoUncoloredDays: 1, tempoUncoloredFirstDay: '2024-06-10', tempoUncoloredLastDay: '2024-06-10',
    })
    expect(textContent).toMatch(/1 jour sans couleur Tempo/)
    expect(textContent).toMatch(/exclu des euros et des kWh/)
  })

  it('signale les jours exclus même quand seule la période précédente est concernée', () => {
    const { textContent } = renderCards({ ...current, tempoUncoloredDays: 0 }, {
      ...previous, avgDailyCost: 0, tempoUncoloredDays: 2,
      tempoUncoloredFirstDay: '2023-03-01', tempoUncoloredLastDay: '2023-03-02',
    })
    expect(textContent).toMatch(/2 jours sans couleur Tempo/)
    expect(textContent).toMatch(/période précédente/i)
  })

  it('omet le bandeau si le compteur vaut zéro ou est absent sur les deux périodes', () => {
    expect(renderCards({ ...current, tempoUncoloredDays: 0 }, { ...previous, tempoUncoloredDays: 0 }).textContent)
      .not.toMatch(/sans couleur Tempo/)
    expect(renderCards(current, previous).textContent).not.toMatch(/sans couleur Tempo/)
  })
})
