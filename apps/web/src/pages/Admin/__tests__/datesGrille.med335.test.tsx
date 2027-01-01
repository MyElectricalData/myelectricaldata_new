import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Offers from '../Offers'
import Contributions from '../Contributions'

const { energyApi } = vi.hoisted(() => ({
  energyApi: {
    getProvidersWithScrapers: vi.fn(),
    getSyncStatus: vi.fn(),
    getOffers: vi.fn(),
    getContributionStats: vi.fn(),
    getPendingContributions: vi.fn(),
    getContributionMessages: vi.fn(),
    updateOffer: vi.fn(),
  },
}))
vi.mock('@/api/energy', () => ({ energyApi }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ hasAction: () => true }) }))

const valid_from = '2026-07-31T22:00:00+00:00'
const offre = {
  id: 'bleu', name: 'Tarif Bleu', provider_id: 'edf', offer_type: 'BASE', power_kva: 6,
  base_price: 0.21, subscription_price: 15, is_active: true, valid_from,
}

function afficher(Page: typeof Offers | typeof Contributions) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-09-15T12:00:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it('affiche le dernier tarif du fournisseur et la date de chaque offre', async () => {
    energyApi.getProvidersWithScrapers.mockResolvedValue({
      success: true, data: { providers: [{ id: 'edf', name: 'EDF', has_scraper: true }], total: 1 },
    })
    energyApi.getSyncStatus.mockResolvedValue({ success: true, data: { sync_in_progress: false } })
    energyApi.getOffers.mockResolvedValue({ success: true, data: [
      { ...offre, id: 'vert', name: 'Tarif Vert', valid_from: '2026-05-01T10:00:00Z' }, offre,
    ] })
    afficher(Offers)
    const dernier = await screen.findByText(/^Tarif du /)
    fireEvent.click(screen.getByRole('button', { name: /^EDF \(2\)/ }))
    const ligne = screen.getByRole('row', { name: /Tarif Bleu/ })
    const date = within(ligne).getByTitle(/^Tarif valide depuis le /)
    expect.soft(dernier).toHaveTextContent('Tarif du août 2026')
    expect.soft(date).toHaveAttribute('title', 'Tarif valide depuis le 01/08/2026')
    expect.soft(date).toHaveTextContent('août 2026')
  })

  it('rend les instants d’origine si une date modifiée revient au jour affiché', async () => {
    const debut = '2026-08-01T00:00:00+00:00'
    energyApi.getProvidersWithScrapers.mockResolvedValue({
      success: true, data: { providers: [{ id: 'edf', name: 'EDF', has_scraper: true }], total: 1 },
    })
    energyApi.getSyncStatus.mockResolvedValue({ success: true, data: { sync_in_progress: false } })
    energyApi.getOffers.mockResolvedValue({ success: true, data: [{ ...offre, valid_from: debut }] })
    energyApi.updateOffer.mockResolvedValue({ success: true })
    afficher(Offers)
    fireEvent.click(await screen.findByRole('button', { name: /^EDF \(1\)/ }))
    fireEvent.click(screen.getByTitle('Éditer'))
    const [champDebut, champFin] = document.querySelectorAll<HTMLInputElement>('input[type="date"]')
    expect(champDebut.value).toBe('2026-08-01')
    for (const value of ['2026-08-02', '2026-08-01']) fireEvent.change(champDebut, { target: { value } })
    fireEvent.change(champFin, { target: { value: '2026-09-30' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await vi.waitFor(() => expect(energyApi.updateOffer).toHaveBeenCalled())
    expect(energyApi.updateOffer.mock.lastCall).toMatchObject(['bleu', { valid_from: debut, valid_to: '2026-09-30' }])
  })

  it('affiche le mois puis le jour dans le détail de la contribution', async () => {
    energyApi.getContributionStats.mockResolvedValue({ success: true, data: { pending_count: 1 } })
    energyApi.getContributionMessages.mockResolvedValue({ success: true, data: [] })
    energyApi.getPendingContributions.mockResolvedValue({ success: true, data: [{
      id: 'proposition', contribution_type: 'NEW_OFFER', status: 'pending', provider_name: 'EDF',
      offer_name: 'Tarif Bleu', offer_type: 'BASE', valid_from, created_at: '2026-09-10T12:00:00Z',
      price_sheet_url: 'https://example.test/tarifs.pdf',
    }] })
    afficher(Contributions)
    const nom = await screen.findByText('Tarif Bleu')
    expect.soft(screen.getByText(/^\S+ 2026$/)).toHaveTextContent('août 2026')
    fireEvent.click(nom)
    expect(screen.getByText(/^Valide depuis/)).toHaveTextContent('Valide depuis : 1 août 2026')
  })
})
