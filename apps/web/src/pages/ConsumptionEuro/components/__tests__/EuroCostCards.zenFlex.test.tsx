import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { EuroCostCards } from '../EuroCostCards'
import type { SelectedOfferWithProvider, YearlyCost } from '../../types/euro.types'

// MED-33 : jours avec relevés absents du calendrier Zen Flex, facturés au prix Éco et signalés
const OFFER: SelectedOfferWithProvider = {
  id: 'zen-flex', provider_id: 'edf', providerName: 'EDF', name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL',
  subscription_price: 12, power_kva: 6, is_active: true,
  hc_price_winter: 0.2142, hp_price_winter: 0.7467, hc_price_summer: 0.1595, hp_price_summer: 0.2142,
}

const yearly = (zenFlexUnknownDays?: number): YearlyCost => ({
  year: '2026', periodLabel: '6 déc. 2025 - 5 déc. 2026', months: [], totalKwh: 100, hcKwh: 50, hpKwh: 50,
  totalCost: 30, consumptionCost: 25, subscriptionCost: 5, hcCost: 10, hpCost: 15, days: 10,
  avgDailyCost: 3, avgMonthlyCost: 90, avgMonthlyKwh: 300,
  ...(zenFlexUnknownDays !== undefined ? { zenFlexUnknownDays } : {}),
})

describe('EuroCostCards : jours sans calendrier Zen Flex', () => {
  it('affiche le nombre de jours comptés en Éco', () => {
    render(<EuroCostCards yearlyCosts={[yearly(3)]} selectedOffer={OFFER} isLoading={false} />)
    expect(screen.getByText(/3 jours sans calendrier Zen Flex, comptés en Éco/)).toBeInTheDocument()
  })

  it('accorde au singulier', () => {
    render(<EuroCostCards yearlyCosts={[yearly(1)]} selectedOffer={OFFER} isLoading={false} />)
    expect(screen.getByText(/1 jour sans calendrier Zen Flex, compté en Éco/)).toBeInTheDocument()
  })

  it("n'affiche rien quand tous les jours sont connus ou hors Zen Flex", () => {
    const { rerender } = render(<EuroCostCards yearlyCosts={[yearly(0)]} selectedOffer={OFFER} isLoading={false} />)
    expect(screen.queryByText(/sans calendrier Zen Flex/)).toBeNull()
    rerender(<EuroCostCards yearlyCosts={[yearly()]} selectedOffer={OFFER} isLoading={false} />)
    expect(screen.queryByText(/sans calendrier Zen Flex/)).toBeNull()
  })
})
