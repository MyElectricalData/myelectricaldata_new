import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { OfferPricingCard } from '../OfferPricingCard'
import type { SelectedOfferWithProvider } from '../../types/euro.types'

// Prix en chaînes, comme l'API les rend
const saisonniere = {
  id: 'offre', provider_id: 'p', providerName: 'Octopus', name: 'Eco Fixe HPHC', offer_type: 'SEASONAL',
  subscription_price: '15.50', power_kva: 6, peak_day_price: null,
  hc_price_winter: '0.20100', hp_price_winter: '0.30200', hc_price_summer: '0.10300', hp_price_summer: '0.15400',
} as unknown as SelectedOfferWithProvider
const enercoop = { ...saisonniere, providerName: 'Enercoop', name: 'FlexiWatt 2 saisons' }
const pointeMobile = { ...enercoop, name: 'FlexiWatt 2 saisons + Pointe Mobile', peak_day_price: '0.53744' } as unknown as SelectedOfferWithProvider

const afficher = (offre: SelectedOfferWithProvider) => {
  render(<MemoryRouter><OfferPricingCard selectedOffer={offre} /></MemoryRouter>)
  fireEvent.click(screen.getByText('Détails'))
}
const prixDe = (label: string) => screen.getByText(label).nextElementSibling?.textContent

// MED-304 : la carte n'affichait aucun prix pour une offre saisonnière
describe('OfferPricingCard : offre saisonnière', () => {
  it('affiche les prix de chaque saison et renvoie aux heures creuses du compteur', () => {
    afficher(saisonniere)
    expect(['HC hiver', 'HP hiver', 'HC été', 'HP été'].map(prixDe)).toEqual(['20.10 c€', '30.20 c€', '10.30 c€', '15.40 c€'])
    expect(screen.getByText(/Les heures creuses sont celles de votre compteur/)).toBeInTheDocument()
    expect(screen.queryByText(/pointe/i)).not.toBeInTheDocument()
    expect(screen.getAllByText('Abonnement')).toHaveLength(1)
  })

  it("annonce les heures creuses d'Enercoop, sans jour de pointe hors option", () => {
    afficher(enercoop)
    expect(screen.getByText(/celles d'Enercoop.*0h-7h et 13h-16h l'hiver, 11h-17h l'été/)).toBeInTheDocument()
    expect(screen.queryByText(/pointe/i)).not.toBeInTheDocument()
  })

  it('affiche le prix de pointe et précise que les jours sont estimés', () => {
    afficher(pointeMobile)
    expect(prixDe('Jours de pointe, HP')).toBe('53.74 c€')
    expect(screen.getByText(/estimés par les 15 premiers jours rouges Tempo/)).toBeInTheDocument()
  })

  it('laisse la carte Zen Flex inchangée', () => {
    afficher({ ...saisonniere, providerName: 'EDF', name: 'Zen Week-End - Option Flex' })
    expect(screen.getByText('HC Éco / Bonus')).toBeInTheDocument()
    expect(screen.queryByText('HC hiver')).not.toBeInTheDocument()
  })
})
