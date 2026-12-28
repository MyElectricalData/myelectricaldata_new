import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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

const tarif = { offer_type: 'BASE', subscription_price: 12, base_price: 0.21 }
const nonSuivies = [
  { ...tarif, id: 'stable-9', name: 'Électricité Stable', power_kva: 9 },
  { ...tarif, id: 'serenite-36', name: 'Électricité Sérénité', power_kva: 36 },
]
const absente = { ...tarif, id: 'serenite-3', name: 'Ancienne puissance', power_kva: 3 }
const changement = {
  ...tarif, id: 'serenite-6', name: 'Électricité Sérénité', power_kva: 6, action: 'replace',
  valid_from: '2026-11-30T23:00:00Z', changes: { base_price: { old: 0.2, new: 0.21 } },
}

function simulerApercu(champs = {}) {
  energyApi.previewRefresh.mockResolvedValue({
    success: true,
    data: { timestamp: '2026-12-28T12:00:00Z', preview: { ALPIQ: {
      fingerprint: 'lecture-alpiq', unread: [],
      offers_to_create: [], offers_to_update: [changement], offers_to_deactivate: [], offers_untracked: nonSuivies,
      conflicts: [], summary: { new: 0, updated: 1, deactivated: 0, untracked: 2, conflicts: 0 },
      ...champs,
    } } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getProvidersWithScrapers.mockResolvedValue({
    success: true, data: { providers: [{ id: 'alpiq', name: 'ALPIQ', has_scraper: true }], total: 1 },
  })
  energyApi.getOffers.mockResolvedValue({ success: true, data: [] })
  energyApi.getSyncStatus.mockResolvedValue({
    success: true, data: { sync_in_progress: false, provider: null, started_at: null, current_step: null, steps: [], progress: 0 },
  })
  energyApi.refreshOffers.mockResolvedValue({ success: true, data: {} })
  simulerApercu()
})

async function ouvrirApercu() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Offers /></QueryClientProvider>)
  const previsualiser = await screen.findByRole('button', { name: 'Prévisualiser' })
  const casesDeLaPage = screen.queryAllByRole('checkbox')
  fireEvent.click(previsualiser)
  await screen.findByRole('heading', { name: /Prévisualisation des changements/ })
  return () => screen.queryAllByRole('checkbox').filter(coche => !casesDeLaPage.includes(coche))
}

const ouvrirOnglet = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

describe('Offres non suivies par la synchronisation', () => {
  it('les montre dans leur onglet, avec leur puissance et sans case à cocher', async () => {
    const casesDeLApercu = await ouvrirApercu()
    ouvrirOnglet('Non suivies (2)')
    for (const offre of nonSuivies) {
      expect(screen.getByText(offre.name)).toBeVisible()
      // Le filtre de la page propose aussi « 9 kVA » : seule la ligne de l'offre compte
      expect(screen.getByText(`${offre.power_kva} kVA`, { selector: 'span' })).toBeVisible()
    }
    expect(casesDeLApercu()).toHaveLength(0)
  })

  it('ne les compte pas parmi les absentes, qui restent les seules à pouvoir être fermées', async () => {
    simulerApercu({ offers_to_deactivate: [absente] })
    const casesDeLApercu = await ouvrirApercu()
    ouvrirOnglet('Absentes du site (1)')
    expect(casesDeLApercu()).toEqual([screen.getByRole('checkbox', { name: 'Fermer Ancienne puissance 3 kVA' })])
    expect(screen.queryByText('Électricité Stable')).not.toBeInTheDocument()
  })

  it('les laisse hors du total et de la demande envoyée', async () => {
    await ouvrirApercu()
    ouvrirOnglet('Non suivies (2)')
    expect(screen.getByText(/^Total des changements\s*:/)).toHaveTextContent(/:\s*1$/)
    ouvrirOnglet('Appliquer les changements')
    await waitFor(() => expect(energyApi.refreshOffers).toHaveBeenCalledWith(
      'ALPIQ', { fingerprint: 'lecture-alpiq', create: [], close: [] },
    ))
  })

  it('n’a rien à appliquer quand elles sont seules', async () => {
    simulerApercu({ offers_to_update: [] })
    await ouvrirApercu()
    expect(screen.getByRole('button', { name: 'Non suivies (2)' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Appliquer les changements' })).toBeDisabled()
  })

  it('renvoie vers cet onglet en cas de lecture partielle, plus vers les absentes', async () => {
    simulerApercu({ unread: ['Document grille.pdf refusé : date de la grille introuvable'] })
    await ouvrirApercu()
    const encart = screen.getByText('Lecture partielle').parentElement
    expect(encart).toHaveTextContent('Document grille.pdf refusé')
    expect(encart).toHaveTextContent('« Non suivies »')
    expect(encart).not.toHaveTextContent('Absentes du site')
  })

  it('accepte la réponse d’un serveur qui ne les connaît pas encore', async () => {
    simulerApercu({ offers_untracked: undefined })
    await ouvrirApercu()
    expect(screen.getByRole('button', { name: 'Non suivies (0)' })).toBeVisible()
  })
})
