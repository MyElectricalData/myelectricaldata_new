import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { OfferPricingCard } from '../OfferPricingCard'

const selectedOffer = {
  id: 'base', provider_id: 'edf', name: 'Tarif Bleu', offer_type: 'BASE',
  base_price: 0.2001, subscription_price: 15.86,
}
function card(isRegulated?: boolean) {
  const props = { selectedOffer, defaultExpanded: false, ...(isRegulated !== undefined && { isRegulated }) }
  return render(<MemoryRouter><OfferPricingCard {...props} /></MemoryRouter>)
}

describe('Carte repliée de la grille tarifaire', () => {
  it('explique que les prix en vigueur sont appliqués chaque jour', () => {
    card(true)
    expect(screen.getByText('Détails')).toBeVisible()
    expect(screen.getByText(/(?=.*prix en vigueur)(?=.*chaque jour)/i)).toBeVisible()
  })
  it.each([undefined, false])('omet cette mention si le mode réglementé vaut %s', mode => {
    const { container } = card(mode)
    expect(screen.getByText('Détails')).toBeVisible()
    expect(container).not.toHaveTextContent(/prix en vigueur/i)
  })
})
