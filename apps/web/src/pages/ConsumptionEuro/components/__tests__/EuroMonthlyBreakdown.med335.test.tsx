import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EuroMonthlyBreakdown } from '../EuroMonthlyBreakdown'

vi.mock('recharts', async importOriginal => ({
  ...await importOriginal<typeof import('recharts')>(), ResponsiveContainer: () => null,
}))

function afficher(mois: string, libelle: string, isRegulated: boolean) {
  const couts = {
    totalKwh: 1000, hcKwh: 0, hpKwh: 1000, consumptionCost: 195.2, subscriptionCost: 18,
    totalCost: 213.2, hcCost: 0, hpCost: 195.2,
  }
  const annee = {
    ...couts, year: '2025', periodLabel: '2025', days: 31, avgDailyCost: 6.88,
    avgMonthlyCost: 213.2, avgMonthlyKwh: 1000,
    months: [{ ...couts, month: mois, monthLabel: libelle, daysWithData: 31 }],
  }
  const offre = {
    id: 'base', name: 'Base', provider_id: 'edf', offer_type: 'BASE',
    subscription_price: 18, base_price: 0.1952, valid_from: '2025-07-31T22:00:00+00:00',
  }
  render(<EuroMonthlyBreakdown yearlyCosts={[annee]} selectedOffer={offre} isDarkMode={false} isRegulated={isRegulated} />)
}

function verifierTaxes(accise: string, tvaAbonnement: string) {
  expect.soft(screen.getByRole('row', { name: /Accise sur l'électricité/ })).toHaveTextContent(accise)
  expect.soft(screen.getByRole('row', { name: /^TVA/ })).toHaveTextContent(tvaAbonnement)
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('applique les prix d’août à la consommation de juillet hors tarif réglementé', () => {
    afficher('2025-07', 'juillet 2025', false)
    verifierTaxes('29,98 €', "3,00 € sur l'abonnement")
  })

  it.each([
    ['2025-07', 'juillet 2025', '33,70 €', "0,94 € sur l'abonnement"],
    ['2025-08', 'août 2025', '29,98 €', "3,00 € sur l'abonnement"],
  ])('conserve les taux de %s au tarif réglementé', (mois, libelle, accise, tva) => {
    afficher(mois, libelle, true)
    verifierTaxes(accise, tva)
  })
})
