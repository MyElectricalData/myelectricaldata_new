import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EuroCostCards } from '../EuroCostCards'
import type { SelectedOfferWithProvider, YearlyCost } from '../../types/euro.types'

const OFFER: SelectedOfferWithProvider = {
  id: 'base-test',
  provider_id: 'test',
  providerName: 'Test',
  name: 'Base test',
  offer_type: 'BASE',
  subscription_price: 12,
  base_price: 0.2,
  power_kva: 6,
  is_active: true,
}

// MED-127 : libellé « Sur N jours (x mois) » de la carte Coût Moyen Mensuel (PR #221)
const yearly = (days: number): YearlyCost => ({
  year: '2026',
  periodLabel: '14 nov. 2025 - 13 nov. 2026',
  months: [],
  totalKwh: days * 10,
  hcKwh: 0,
  hpKwh: days * 10,
  totalCost: days * 2.4,
  consumptionCost: days * 2,
  subscriptionCost: days * 0.4,
  hcCost: 0,
  hpCost: days * 2,
  days,
  avgDailyCost: 2.4,
  avgMonthlyCost: 2.4 * (365.25 / 12),
  avgMonthlyKwh: 10 * (365.25 / 12),
})

const coverage = (days: number) => {
  render(<EuroCostCards yearlyCosts={[yearly(days)]} selectedOffer={OFFER} isLoading={false} />)
  // Le JSX découpe la ligne en plusieurs nœuds texte : on cherche le bloc feuille dont le texte complet commence par « Sur »
  return screen.getByText((_, el) => !!el && el.children.length === 0 && /^Sur \d+ jours?/.test(el.textContent ?? '')).textContent
}

describe('EuroCostCards : jours couverts de la moyenne mensuelle', () => {
  it('accorde « jour » au singulier', () => {
    expect(coverage(1)).toBe('Sur 1 jour')
  })

  it("n'affiche pas d'équivalent en mois sous un mois couvert (jamais « 0 mois »)", () => {
    expect(coverage(5)).toBe('Sur 5 jours')
  })

  it("donne l'équivalent en mois sur une année couverte", () => {
    expect(coverage(365)).toBe('Sur 365 jours (12 mois)')
  })

  it("donne l'équivalent en mois au dixième au-delà d'un mois couvert", () => {
    expect(coverage(100)).toBe('Sur 100 jours (3,3 mois)')
  })
})
