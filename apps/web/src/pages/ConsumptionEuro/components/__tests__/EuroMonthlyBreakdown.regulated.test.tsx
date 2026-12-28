import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EuroMonthlyBreakdown } from '../EuroMonthlyBreakdown'

vi.mock('recharts', async importOriginal => ({
  ...await importOriginal<typeof import('recharts')>(), ResponsiveContainer: () => null,
}))

// Dix kWh à 0,2 € et 1 € d'abonnement, soit 3 € TTC.
const amounts = { totalKwh: 10, hcKwh: 0, hpKwh: 10, consumptionCost: 2, subscriptionCost: 1, totalCost: 3, hcCost: 0, hpCost: 2 }
const year = {
  ...amounts, year: '2024', periodLabel: '2024', days: 1, avgDailyCost: 3, avgMonthlyCost: 91.3125, avgMonthlyKwh: 304.375,
  months: [{ ...amounts, month: '2024-06', monthLabel: 'juin 2024', daysWithData: 1 }],
}
function breakdown(isRegulated?: boolean) {
  const props = {
    yearlyCosts: [year], isDarkMode: false, ...(isRegulated !== undefined && { isRegulated }),
    selectedOffer: {
      id: 'offre', name: 'Tarif Bleu', provider_id: 'edf', offer_type: 'BASE',
      subscription_price: 15, base_price: 0.2, valid_from: '2026-02-01',
    },
  }
  return render(<EuroMonthlyBreakdown {...props} />).container
}

describe('Taux des taxes dans le détail mensuel', () => {
  it('applique les taux du mois consommé pour les grilles réglementées', () => {
    expect(breakdown(true)).toHaveTextContent(/Accise au tarif légal en vigueur chaque mois/i)
    // Accise de juin 2024 : 10 × 0,021 = 0,21 €.
    expect(screen.getByRole('row', { name: /Accise sur l'électricité/ })).toHaveTextContent(/0,21\s*€/)
  })
  it.each([false, undefined])('garde les taux de la date des prix si le mode réglementé vaut %s', mode => {
    expect(breakdown(mode)).toHaveTextContent(/à la date des prix de l'offre \(février 2026\)/i)
    // Accise de février 2026 : 10 × 0,03085 = 0,3085 €, arrondis à 0,31 €.
    expect(screen.getByRole('row', { name: /Accise sur l'électricité/ })).toHaveTextContent(/0,31\s*€/)
  })
})
