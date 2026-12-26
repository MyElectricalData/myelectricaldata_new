import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const { energyApi, toast } = vi.hoisted(() => ({
  energyApi: {
    getProvidersWithScrapers: vi.fn(),
    getOffers: vi.fn(),
    getSyncStatus: vi.fn(),
    previewRefresh: vi.fn(),
    refreshOffers: vi.fn(),
  },
  toast: { success: vi.fn(), error: vi.fn(), dismiss: vi.fn() },
}))
vi.mock('@/api/energy', () => ({ energyApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ hasAction: () => true }) }))

import Offers from '@/pages/Admin/Offers'

const edf = { id: 'edf', name: 'EDF', has_scraper: true }
const nonLus = ['Tarif Vert 9 kVA', 'Option week-end']
const titreZone = 'Fournisseurs sans synchronisation'

function simulerFournisseurs(...fournisseurs: (typeof edf)[]) {
  energyApi.getProvidersWithScrapers.mockResolvedValue({
    success: true, data: { providers: fournisseurs, total: fournisseurs.length },
  })
}

function simulerApercu(champs = {}) {
  energyApi.previewRefresh.mockResolvedValue({
    success: true,
    data: { timestamp: '2026-12-10T12:00:00Z', preview: { EDF: {
      fingerprint: 'lecture-edf', unread: nonLus,
      offers_to_update: [{
        id: 'bleu', name: 'Tarif Bleu', offer_type: 'BASE', power_kva: 6,
        action: 'replace', valid_from: '2026-12-01T00:00:00Z',
        changes: { base_price: { old: 0.20, new: 0.21 } },
      }],
      offers_to_create: [], offers_to_deactivate: [], conflicts: [],
      summary: { new: 0, updated: 1, deactivated: 0, conflicts: 0 },
      ...champs,
    } } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  simulerFournisseurs(edf)
  simulerApercu()
  energyApi.getOffers.mockResolvedValue({ success: true, data: [] })
  energyApi.getSyncStatus.mockResolvedValue({
    success: true, data: { sync_in_progress: false, provider: null, started_at: null, current_step: null, steps: [], progress: 0 },
  })
  energyApi.refreshOffers.mockResolvedValue({ success: true, data: {} })
})

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Offers /></QueryClientProvider>)
}

async function ouvrirApercu() {
  afficherPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Prévisualiser' }))
  await screen.findByRole('heading', { name: /Prévisualisation des changements/ })
}

describe('Lecture des tarifs', () => {
  it('nomme les tarifs non lus dans l’aperçu et applique la mise à jour', async () => {
    await ouvrirApercu()
    expect(screen.getByText(/Lecture partielle/i)).toBeVisible()
    for (const nom of nonLus) expect(screen.getByText(nom)).toBeVisible()
    expect(screen.queryByText(/Données de secours/i)).not.toBeInTheDocument()
    const appliquer = screen.getByRole('button', { name: 'Appliquer les changements' })
    expect(appliquer).toBeEnabled()
    fireEvent.click(appliquer)
    await waitFor(() => expect(energyApi.refreshOffers).toHaveBeenCalledWith(
      'EDF', { fingerprint: 'lecture-edf', create: [], close: [] },
    ))
  })

  it('ignore l’ancien indicateur de secours', async () => {
    simulerApercu({ used_fallback: true, fallback_reason: 'Document absent' })
    await ouvrirApercu()
    expect(screen.queryByText(/Données de secours/i)).not.toBeInTheDocument()
  })

  it('regroupe les fournisseurs dont les tarifs dépendent des contributions', async () => {
    simulerFournisseurs(edf, { id: 'engie', name: 'Engie', has_scraper: false },
      { id: 'octopus', name: 'Octopus', has_scraper: false })
    afficherPage()
    const bouton = await screen.findByRole('button', { name: 'Prévisualiser' })
    const zone = within(screen.getByRole('region', { name: titreZone }))
    for (const nom of ['Engie', 'Octopus']) expect(zone.getByText(nom)).toBeVisible()
    expect(zone.getByText(/contribution/i)).toBeVisible()
    expect(zone.queryByRole('button', { name: /Prévisualiser/i })).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /Prévisualiser/i })).toEqual([bouton])
  })

  it('omet la zone lorsque tous les fournisseurs ont un scraper', async () => {
    afficherPage()
    await screen.findByRole('button', { name: 'Prévisualiser' })
    expect(screen.queryByRole('region', { name: titreZone })).not.toBeInTheDocument()
    expect(screen.queryByText(titreZone)).not.toBeInTheDocument()
  })
})
