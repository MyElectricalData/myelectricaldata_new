import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useAllOffersState } from '../hooks/useAllOffersState'
import ProviderSelector from '../components/alloffers/ProviderSelector'
import NewProviderForm from '../components/alloffers/NewProviderForm'

const { droits, api } = vi.hoisted(() => ({
  droits: { moderateur: false },
  api: { getProviders: vi.fn(), getOffers: vi.fn(), createProvider: vi.fn(), submitContribution: vi.fn() },
}))
vi.mock('@/api/energy', () => ({ energyApi: api }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: async () => [] } }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: () => false, isModerator: () => droits.moderateur, hasPermission: () => false }),
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

const fournisseurs = [{ id: 'edf', name: 'EDF' }, { id: 'enercoop', name: 'Enercoop' }]
const nouveau = { id: 'soleil', name: 'Soleil' }
const prix = { coop: { hc_price: '0.17' } }
const puissance = {
  power: 9, offer_name: 'Coop', offer_type: 'HC_HP',
  fields: { subscription_price: '20', hc_price: '0.15', hp_price: '0.25' },
}
const groupe = {
  name: 'Éolien', validFrom: '2026-09-01', validTo: '',
  powers: [{ power: 6, fields: { subscription_price: '18', hc_price: '0.16', hp_price: '0.24' } }],
}

let etat: ReturnType<typeof useAllOffersState>

function Edition() {
  etat = useAllOffersState()
  return (
    <>
      <ProviderSelector state={etat} showAIMode={false} />
      <NewProviderForm state={etat} />
    </>
  )
}

async function preparer(moderateur = false) {
  droits.moderateur = moderateur
  api.getProviders.mockResolvedValue({ success: true, data: fournisseurs })
  api.getOffers.mockResolvedValue({ success: true, data: [
    { id: 'bleu', name: 'Bleu', provider_id: 'edf', offer_type: 'BASE', power_kva: 6, base_price: 0.21, subscription_price: 15 },
    { id: 'coop', name: 'Coop', provider_id: 'enercoop', offer_type: 'HC_HP', power_kva: 6,
      hc_price: 0.15, hp_price: 0.25, subscription_price: 18 },
  ] })
  api.submitContribution.mockResolvedValue({ success: true, data: { id: 'proposition' } })
  api.createProvider.mockImplementation(async () => {
    api.getProviders.mockResolvedValue({ success: true, data: [...fournisseurs, nouveau] })
    return { success: true, data: nouveau }
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Edition /></QueryClientProvider>)
  await waitFor(() => expect(etat.filterOfferType).toBe('BASE'))
  act(() => etat.setIsEditMode(true))
  fireEvent.click(screen.getByText('Enercoop'))
  await waitFor(() => expect(etat.filterOfferType).toBe('HC_HP'))
  expect(etat.filterProvider).toBe('enercoop')
}

// Laisser passer les effets de changement de fournisseur et de type.
async function stabiliser() {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(etat.confirmDialog).toBeNull()
}

async function ouvrir(avecPrix = true) {
  if (avecPrix) act(() => etat.setEditedOffers(prix))
  fireEvent.click(screen.getByRole('button', { name: 'Proposer un nouveau fournisseur' }))
  await stabiliser()
  expect(screen.getByPlaceholderText(/OHM Energie/)).toBeVisible()
}

async function envoyer(moderateur: boolean) {
  fireEvent.change(screen.getByPlaceholderText(/OHM Energie/), { target: { value: 'Soleil' } })
  if (!moderateur) {
    fireEvent.change(screen.getByLabelText(/grille|fiche des prix/i), { target: { value: 'https://example.test/grille.pdf' } })
  }
  fireEvent.click(screen.getByRole('button', { name: moderateur ? 'Créer le fournisseur' : 'Proposer le fournisseur' }))
  await waitFor(() => expect(screen.queryByPlaceholderText(/OHM Energie/)).not.toBeInTheDocument())
  if (moderateur) await screen.findByText('Soleil')
  else expect(api.submitContribution).toHaveBeenCalledTimes(1)
  await stabiliser()
}

function verifierSaisie() {
  expect.soft(etat.filterProvider).toBe('enercoop')
  expect.soft(etat.filterOfferType).toBe('HC_HP')
  expect.soft(etat.editedOffers).toEqual({ coop: { hc_price: '0.17' } })
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-08-31T22:30:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  beforeEach(() => { vi.clearAllMocks() })

  it('conserve le prix et la sélection à l’ouverture', async () => {
    await preparer()
    await ouvrir()
    verifierSaisie()
  })

  it('conserve le prix et la sélection à l’annulation', async () => {
    await preparer()
    await ouvrir()
    fireEvent.click(screen.getByText('Annuler'))
    await stabiliser()
    expect(screen.queryByPlaceholderText(/OHM Energie/)).not.toBeInTheDocument()
    verifierSaisie()
  })

  it('conserve la puissance et le groupe à l’ouverture et à l’annulation', async () => {
    await preparer()
    act(() => {
      etat.setNewPowersData([puissance])
      etat.setNewGroups([groupe])
    })
    await ouvrir()
    expect.soft(etat.newPowersData).toEqual([puissance])
    expect.soft(etat.newGroups).toEqual([groupe])
    fireEvent.click(screen.getByText('Annuler'))
    await stabiliser()
    expect.soft(etat.newPowersData).toEqual([puissance])
    expect.soft(etat.newGroups).toEqual([groupe])
    verifierSaisie()
  })

  it('conserve la saisie après la proposition du contributeur', async () => {
    await preparer()
    await ouvrir()
    await envoyer(false)
    verifierSaisie()
  })

  it('conserve la saisie après la création par le modérateur', async () => {
    await preparer(true)
    await ouvrir()
    await envoyer(true)
    verifierSaisie()
  })

  it('conserve le prix saisi pendant la création par le modérateur', async () => {
    await preparer(true)
    let repondre = () => {}
    api.createProvider.mockImplementation(() => new Promise(resolve => {
      repondre = () => resolve({ success: true, data: nouveau })
    }))
    await ouvrir(false)
    fireEvent.change(screen.getByPlaceholderText(/OHM Energie/), { target: { value: 'Soleil' } })
    fireEvent.click(screen.getByRole('button', { name: 'Créer le fournisseur' }))
    act(() => etat.setEditedOffers(prix))
    await act(async () => { repondre() })
    await stabiliser()
    expect(screen.queryByPlaceholderText(/OHM Energie/)).not.toBeInTheDocument()
    verifierSaisie()
  })

  it('sélectionne le fournisseur créé en l’absence de modifications', async () => {
    await preparer(true)
    await ouvrir(false)
    await envoyer(true)
    expect(etat.filterProvider).toBe('soleil')
  })
})
