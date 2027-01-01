import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { OfferPricingCard } from '../OfferPricingCard'

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-09-10T12:00:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it.each([
    ['2026-07-31T22:00:00+00:00', 'Offre close depuis le 01/08/2026'],
    ['2026-08-31T21:59:59+00:00', 'Offre close depuis le 31/08/2026'],
  ])('date la clôture du %s à Paris', (valid_to, libelle) => {
    const offre = {
      id: 'bleu', provider_id: 'edf', providerName: 'EDF', name: 'Tarif Bleu',
      offer_type: 'BASE', subscription_price: 12, base_price: 0.2, power_kva: 6, valid_to,
    }
    render(
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <OfferPricingCard selectedOffer={offre} isOfferClosed />
      </MemoryRouter>,
    )
    expect(screen.getByText(/^Offre close/)).toHaveTextContent(libelle)
  })
})
