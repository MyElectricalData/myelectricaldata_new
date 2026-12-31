// MED-302 : informer le contributeur de la licence des données avant chaque envoi.
import { useEffect } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createTestQueryClient, mockOffers, mockProviders, renderWithProviders } from './test-helpers'

const { droits, energyApi } = vi.hoisted(() => ({
  droits: { moderateur: false },
  energyApi: {
    getProviders: vi.fn(),
    getOffers: vi.fn(),
    createProvider: vi.fn(),
    submitContribution: vi.fn(),
    submitContributionBatch: vi.fn(),
  },
}))

vi.mock('@/api/energy', () => ({ energyApi }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn(async () => []) } }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: () => false, isModerator: () => droits.moderateur, hasPermission: () => false }),
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

import { useAllOffersState } from '../hooks/useAllOffersState'
import RecapModal from '../components/alloffers/RecapModal'
import NewProviderForm from '../components/alloffers/NewProviderForm'

const LICENCE = 'https://github.com/MyElectricalData/myelectricaldata_new/blob/main/LICENSE-DATA.md'
const GRILLE = 'https://example.org/grille.pdf'
const offre = mockOffers[0]

beforeEach(() => {
  droits.moderateur = false
  energyApi.getProviders.mockResolvedValue({ success: true, data: mockProviders })
  energyApi.getOffers.mockResolvedValue({ success: true, data: [offre] })
})

function verifierLicenceAvant(zone: HTMLElement, ...boutons: HTMLElement[]) {
  const { getByText, getAllByRole } = within(zone)
  const mention = getByText(/CC BY 4\.0/)
  expect(mention).toBeVisible()

  // Le lien peut porter le nom de la licence ou avoir un libellé distinct.
  const lien = getAllByRole('link').find(element => element.getAttribute('href') === LICENCE)
  if (!lien) throw new Error(`Lien vers la licence introuvable (${LICENCE})`)
  expect(lien).toBeVisible()
  expect(lien).toHaveAttribute('target', '_blank')
  expect(lien).toHaveAttribute('rel', expect.stringMatching(/(?:^|\s)noopener(?:\s|$)/))

  for (const bouton of boutons) {
    expect(bouton).toBeEnabled()
    expect(mention.compareDocumentPosition(bouton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(lien.compareDocumentPosition(bouton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  }
}

function FormulaireFournisseur() {
  const state = useAllOffersState()
  const { setIsAddingProvider } = state
  useEffect(() => setIsAddingProvider(true), [setIsAddingProvider])
  return <NewProviderForm state={state} />
}

describe('Licence des données du catalogue d’offres', () => {
  it.each([
    { profil: 'un contributeur', moderateur: false },
    { profil: 'un modérateur', moderateur: true },
  ])('affiche la licence dans le pied du récapitulatif avant les actions d’envoi pour $profil', async ({ moderateur }) => {
    droits.moderateur = moderateur
    const client = createTestQueryClient()
    const { result } = renderHook(useAllOffersState, {
      wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    })
    await waitFor(() => expect(result.current.filterOfferType).toBe(offre.offer_type))
    act(() => {
      result.current.updateField(offre.id, 'subscription_price', '18.50')
      result.current.setPriceSheetUrl(GRILLE)
      result.current.openRecapModal()
    })
    render(<RecapModal state={result.current} submitAllModifications={vi.fn()} submittingOffers={false} />)

    const soumettre = screen.getByRole('button', { name: /Soumettre/i })
    // Le pied actuel est un bloc fixé en bas de la fenêtre, sans balise footer.
    const pied = soumettre.closest<HTMLElement>('footer, [role="contentinfo"], .bottom-0')
    if (!pied) throw new Error('Pied du récapitulatif introuvable')
    const boutons = [soumettre]
    if (moderateur) boutons.push(screen.getByRole('button', { name: /Appliquer directement/i }))
    verifierLicenceAvant(pied, ...boutons)
  })

  it.each([
    { profil: 'un contributeur', moderateur: false, envoi: /Proposer le fournisseur/ },
    { profil: 'un modérateur', moderateur: true, envoi: /Créer le fournisseur/ },
  ])('affiche la licence avant l’envoi d’un nouveau fournisseur pour $profil', async ({ moderateur, envoi }) => {
    droits.moderateur = moderateur
    const user = userEvent.setup()
    const { container } = renderWithProviders(<FormulaireFournisseur />)
    await user.type(await screen.findByPlaceholderText(/OHM Energie/), 'Plenitude')
    // La création directe d'un modérateur ne demande pas de grille tarifaire
    if (!moderateur) await user.type(screen.getByLabelText(/grille|fiche des prix/i), GRILLE)

    verifierLicenceAvant(container, screen.getByRole('button', { name: envoi }))
  })
})
