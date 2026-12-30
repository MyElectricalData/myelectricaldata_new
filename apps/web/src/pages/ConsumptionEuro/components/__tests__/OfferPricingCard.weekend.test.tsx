import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { OfferPricingCard } from '../OfferPricingCard'
import type { SelectedOfferWithProvider } from '../../types/euro.types'

// Prix en chaînes, comme l'API les rend
const base = {
  id: 'offre', provider_id: 'p', providerName: 'EDF', name: 'Zen Week-End', offer_type: 'BASE_WEEKEND',
  subscription_price: '15.50', power_kva: 6, base_price: '0.20100', base_price_weekend: '0.15200',
} as unknown as SelectedOfferWithProvider
const hc = {
  ...base, offer_type: 'HC_WEEKEND', base_price: null, base_price_weekend: null,
  hc_price: '0.16300', hp_price: '0.21400', hc_price_weekend: '0.14500', hp_price_weekend: '0.14500',
} as unknown as SelectedOfferWithProvider
const enercoop = { ...hc, providerName: 'Enercoop', name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND' }
const ohm = { ...enercoop, providerName: 'OHM', name: 'Week-end' }

const afficher = (offre: SelectedOfferWithProvider) => {
  render(<MemoryRouter><OfferPricingCard selectedOffer={offre} /></MemoryRouter>)
  fireEvent.click(screen.getByText('Détails'))
}
const prixDe = (label: string) => screen.getByText(label).nextElementSibling?.textContent

// MED-306 : la carte ne montrait que les prix de semaine
describe('OfferPricingCard : offre à tarif de week-end', () => {
  it('affiche les deux prix de base et compte les jours fériés', () => {
    afficher(base)
    expect(['Semaine', 'Week-end et jours fériés'].map(prixDe)).toEqual(['20.10 c€', '15.20 c€'])
    expect(screen.getByText(/samedis, dimanches et jours fériés nationaux, toute la journée/)).toBeInTheDocument()
    expect(screen.queryByText(/heures creuses/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/jour choisi/)).not.toBeInTheDocument()
    expect(screen.getAllByText('Abonnement')).toHaveLength(1)
  })

  it('affiche les prix de semaine et de week-end aux heures creuses du compteur', () => {
    afficher(hc)
    expect(['HC semaine', 'HP semaine', 'Week-end et jours fériés'].map(prixDe)).toEqual(['16.30 c€', '21.40 c€', '14.50 c€'])
    expect(screen.getByText(/En semaine, les heures creuses sont celles de votre compteur\./)).toBeInTheDocument()
    expect(screen.queryByText(/peut en fixer/)).not.toBeInTheDocument()
  })

  it("annonce les heures creuses d'Enercoop", () => {
    afficher(enercoop)
    expect(screen.getByText(/En semaine, les heures creuses sont fixées par l'offre : 23h-6h\./)).toBeInTheDocument()
  })

  it.each(['OHM', 'Ohm Énergie'])("précise que %s peut fixer d'autres heures creuses et ne compte pas les jours fériés", providerName => {
    afficher({ ...ohm, providerName })
    expect(prixDe('Week-end')).toBe('14.50 c€')
    expect(screen.getByText(new RegExp(`${providerName} peut en fixer d'autres`))).toBeInTheDocument()
    expect(screen.queryByText(/fériés/)).not.toBeInTheDocument()
  })

  it.each([
    [base, /jour choisi.*n'est pas pris en compte/],
    [hc, /jour choisi.*n'est compté que si vous le cochez/],
  ])('signale le jour choisi de Zen Week-End Plus ($offer_type)', (offre, texte) => {
    afficher({ ...offre, name: 'Zen Week-End Plus' })
    expect(screen.getByText(texte)).toBeInTheDocument()
  })

  it('reprend le prix ordinaire sans prix de week-end', () => {
    afficher({ ...hc, hc_price_weekend: undefined })
    expect(prixDe('Week-end et jours fériés')).toBe('16.30 c€')
  })
})
