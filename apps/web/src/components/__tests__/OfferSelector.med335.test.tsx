import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import OfferSelector from '../OfferSelector'

const { getOffers } = vi.hoisted(() => ({ getOffers: vi.fn() }))
vi.mock('@/api/energy', () => ({
  energyApi: {
    getOffers,
    getProviders: async () => ({ success: true, data: [{ id: 'edf', name: 'EDF' }] }),
  },
}))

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
    ['2026-07-31T21:59:59+00:00', "jusqu'à juil. 2026"],
    ['2026-07-31T22:00:00+00:00', "jusqu'à août 2026"],
  ])('affiche le mois de fin de l’offre expirée le %s', async (valid_to, libelle) => {
    const offre = { id: 'bleu', name: 'Tarif Bleu', provider_id: 'edf', offer_type: 'BASE', power_kva: 6, valid_to }
    getOffers.mockResolvedValue({ success: true, data: [offre] })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <OfferSelector selectedOfferId="bleu" subscribedPower={6} onChange={vi.fn()} showExpired />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Tarif Bleu' }))
    expect(screen.getByText(/^jusqu'à/)).toHaveTextContent(libelle)
  })
})
