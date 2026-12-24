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

const fournisseur = 'Énergie du Val'
const fingerprint = 'grille-val-42'
const tarif = { offer_type: 'BASE', power_kva: 6, subscription_price: 12, base_price: 0.21 }
const debut = '2026-11-30T23:00:00Z'

const apercu = {
  fingerprint,
  offers_to_create: [
    { ...tarif, key: 'cle-a', name: 'Aurore', valid_from: debut },
    { ...tarif, key: 'cle-b', name: 'Brise', valid_from: debut },
  ],
  offers_to_update: [{
    ...tarif, id: 'tarif-c', name: 'Clairière', action: 'replace', valid_from: debut,
    changes: { base_price: { old: 0.20, new: 0.21 } },
  }],
  offers_to_deactivate: [
    { ...tarif, id: 'tarif-d', name: 'Dune' },
    { ...tarif, id: 'tarif-e', name: 'Estuaire' },
  ],
  conflicts: [{ name: 'Forêt', offer_type: 'BASE', power_kva: 9, reason: 'older_date' }],
  used_fallback: false,
  fallback_reason: null as string | null,
}

function simulerApercu(modifications: Partial<typeof apercu> = {}) {
  const valeurs = { ...apercu, ...modifications }
  energyApi.previewRefresh.mockResolvedValue({
    success: true,
    data: {
      timestamp: '2026-12-10T12:00:00Z',
      preview: { [fournisseur]: {
        ...valeurs,
        summary: {
          new: valeurs.offers_to_create.length,
          updated: valeurs.offers_to_update.length,
          deactivated: valeurs.offers_to_deactivate.length,
          conflicts: valeurs.conflicts.length,
        },
      } },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getProvidersWithScrapers.mockResolvedValue({
    success: true, data: { providers: [{ id: 'val', name: fournisseur, has_scraper: true }], total: 1 },
  })
  energyApi.getOffers.mockResolvedValue({ success: true, data: [] })
  energyApi.getSyncStatus.mockResolvedValue({
    success: true, data: { sync_in_progress: false, provider: null, started_at: null, current_step: null, steps: [], progress: 0 },
  })
  energyApi.refreshOffers.mockResolvedValue({ success: true, data: {} })
  simulerApercu()
})

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Offers /></QueryClientProvider>)
}

async function previsualiser() {
  fireEvent.click(await screen.findByRole('button', { name: 'Prévisualiser' }))
  await screen.findByRole('heading', { name: /Prévisualisation des changements/ })
}

async function ouvrirApercu() {
  afficherPage()
  await previsualiser()
}

const bouton = (name: string) => screen.getByRole('button', { name })
const cliquer = (name: string) => fireEvent.click(bouton(name))
const caseOffre = (name: string) => screen.getByRole('checkbox', { name })
const appliquer = 'Appliquer les changements'
const nouvelles = 'Nouvelles offres (2)'
const absentes = 'Absentes du site (2)'
const misesAJour = 'Mises à jour (1)'
const verifierTotal = (n: number) =>
  expect(screen.getByText(/^Total des changements\s*:/)).toHaveTextContent(new RegExp(`Total des changements\\s*:\\s*${n}$`))

describe('Synchronisation des offres du fournisseur', () => {
  it('ouvre l’aperçu du fournisseur et affiche la mise à jour annoncée', async () => {
    await ouvrirApercu()
    expect(energyApi.previewRefresh).toHaveBeenCalledWith(fournisseur)
    cliquer(misesAJour)
    expect(screen.getByText('Clairière')).toBeVisible()
  })

  it('propose chaque création et chaque fermeture décochées à l’ouverture', async () => {
    await ouvrirApercu()
    cliquer(nouvelles)
    for (const offre of apercu.offers_to_create) {
      expect(caseOffre(`Créer ${offre.name} ${offre.power_kva} kVA`)).not.toBeChecked()
    }
    cliquer(absentes)
    expect(screen.queryByRole('button', { name: /Désactivations/ })).not.toBeInTheDocument()
    for (const offre of apercu.offers_to_deactivate) {
      expect(caseOffre(`Fermer ${offre.name} ${offre.power_kva} kVA`)).not.toBeChecked()
    }
    expect(screen.queryByText(/Sera désactivée/i)).not.toBeInTheDocument()
  })

  it('ajuste le total des mises à jour à chaque sélection et désélection', async () => {
    await ouvrirApercu()
    verifierTotal(1)
    cliquer(nouvelles)
    fireEvent.click(caseOffre('Créer Aurore 6 kVA'))
    verifierTotal(2)
    cliquer(absentes)
    fireEvent.click(caseOffre('Fermer Estuaire 6 kVA'))
    verifierTotal(3)
    cliquer(nouvelles)
    fireEvent.click(caseOffre('Créer Aurore 6 kVA'))
    verifierTotal(2)
  })

  it('applique uniquement la clé et l’identifiant cochés avec l’empreinte de l’aperçu', async () => {
    await ouvrirApercu()
    cliquer(nouvelles)
    fireEvent.click(caseOffre('Créer Brise 6 kVA'))
    cliquer(absentes)
    fireEvent.click(caseOffre('Fermer Dune 6 kVA'))
    cliquer(appliquer)
    await waitFor(() => expect(energyApi.refreshOffers).toHaveBeenCalledTimes(1))
    expect(energyApi.refreshOffers).toHaveBeenCalledWith(fournisseur, { fingerprint, create: ['cle-b'], close: ['tarif-d'] })
  })

  it('applique la mise à jour seule avec deux listes vides en l’absence de sélection', async () => {
    await ouvrirApercu()
    cliquer(appliquer)
    await waitFor(() => expect(energyApi.refreshOffers).toHaveBeenCalledTimes(1))
    expect(energyApi.refreshOffers).toHaveBeenCalledWith(fournisseur, { fingerprint, create: [], close: [] })
  })

  it('désactive l’application tant que le total vaut zéro', async () => {
    simulerApercu({ offers_to_update: [] })
    await ouvrirApercu()
    expect(bouton(appliquer)).toBeDisabled()
    verifierTotal(0)
    cliquer(nouvelles)
    fireEvent.click(caseOffre('Créer Brise 6 kVA'))
    expect(bouton(appliquer)).toBeEnabled()
    fireEvent.click(caseOffre('Créer Brise 6 kVA'))
    expect(bouton(appliquer)).toBeDisabled()
  })

  it('désactive l’application de données de secours même avec une mise à jour', async () => {
    simulerApercu({ used_fallback: true, fallback_reason: 'Grille indisponible' })
    await ouvrirApercu()
    cliquer(misesAJour)
    expect(screen.getByText('Clairière')).toBeVisible()
    expect(bouton(appliquer)).toBeDisabled()
  })

  it.each([
    ['older_date', /antérieur|\bancien(?:ne)?\b|précédent|plus tôt/i],
    ['missing_price', /(?:prix|tarif).*?(?:absent|manquant|incomplet|renseigné)|(?:absence|manque) de (?:prix|tarif)/i],
    ['duplicate_scraped', /doublon|dupliqu|double|plusieurs/i],
    ['duplicate_open', /doublon|dupliqu|double|plusieurs/i],
  ] as const)('affiche le motif du conflit %s en français sans proposer de case', async (reason, motif) => {
    simulerApercu({ conflicts: [{ ...apercu.conflicts[0], reason }] })
    afficherPage()
    await screen.findByRole('button', { name: 'Prévisualiser' })
    const casesDeLaPage = screen.queryAllByRole('checkbox')
    await previsualiser()
    cliquer('Conflits (1)')
    expect(screen.getByText('Forêt')).toBeVisible()
    expect(screen.getByText(motif)).toBeVisible()
    expect(screen.queryByText(new RegExp(reason))).not.toBeInTheDocument()
    expect(screen.queryAllByRole('checkbox').filter(caseVisible => !casesDeLaPage.includes(caseVisible))).toHaveLength(0)
  })

  it('affiche la date de début de la mise à jour au jour de Paris', async () => {
    await ouvrirApercu()
    cliquer(misesAJour)
    expect(screen.getByText(/01\/12\/2026/)).toBeVisible()
  })

  it('affiche le message du serveur lorsque l’aperçu est périmé', async () => {
    const message = 'La grille du Val a changé depuis la prévisualisation.'
    energyApi.refreshOffers.mockResolvedValue({ success: false, error: { code: 'PREVIEW_STALE', message } })
    await ouvrirApercu()
    cliquer(appliquer)
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.error).toHaveBeenCalledWith(message)
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('affiche le motif du serveur, jusqu’à fermeture, lorsque la lecture échoue', async () => {
    const message = 'Les tarifs du Val n’ont pas pu être lus : adresse introuvable, HTTP 404.'
    energyApi.previewRefresh.mockResolvedValue({ success: false, error: { code: 'PREVIEW_FAILED', message } })
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Prévisualiser' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message, { duration: 0 }))
  })

  it('retire le motif d’un échec précédent quand un nouvel aperçu est lancé', async () => {
    energyApi.previewRefresh.mockResolvedValueOnce({ success: false, error: { code: 'PREVIEW_FAILED', message: 'Site injoignable.' } })
    toast.error.mockReturnValueOnce('toast-echec')
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Prévisualiser' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(toast.dismiss).not.toHaveBeenCalled()
    await previsualiser()
    expect(toast.dismiss).toHaveBeenCalledWith('toast-echec')
  })

  it('efface les choix de création et de fermeture à la réouverture', async () => {
    await ouvrirApercu()
    cliquer(nouvelles)
    fireEvent.click(caseOffre('Créer Brise 6 kVA'))
    cliquer(absentes)
    fireEvent.click(caseOffre('Fermer Dune 6 kVA'))
    cliquer('Annuler')
    await previsualiser()
    cliquer(nouvelles)
    expect(caseOffre('Créer Brise 6 kVA')).not.toBeChecked()
    cliquer(absentes)
    expect(caseOffre('Fermer Dune 6 kVA')).not.toBeChecked()
    verifierTotal(1)
  })
})
