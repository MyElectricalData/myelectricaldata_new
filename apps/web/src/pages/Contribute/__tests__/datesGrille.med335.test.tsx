import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useAllOffersState, type AllOffersState } from '../hooks/useAllOffersState'
import { getGroupPeriodLabel } from '../utils/offerPricing'
import OfferGroupCard, { GroupDateEditor } from '../components/alloffers/OfferGroupCard'
import ExpiredOffersSection from '../components/alloffers/ExpiredOffersSection'
import RecapModal from '../components/alloffers/RecapModal'
import { AddNewGroupButton, EmptyTypeMessage } from '../components/alloffers/NewGroupForm'
import OfferTypeSelector from '../components/alloffers/OfferTypeSelector'
import NewProviderForm from '../components/alloffers/NewProviderForm'
import ValidityPeriodManager from '../components/ValidityPeriodManager'

const api = vi.hoisted(() => ({
  getProviders: vi.fn(), getOffers: vi.fn(), submitContribution: vi.fn(), submitContributionBatch: vi.fn(),
}))
vi.mock('@/api/energy', () => ({ energyApi: api }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: async () => [] } }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: () => false, isModerator: () => false, hasPermission: () => false }),
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

const debut = '2026-07-31T22:00:00+00:00'
const fin = '2026-08-31T21:59:59+00:00'
const offre = {
  id: 'bleu', provider_id: 'edf', name: 'Bleu', offer_type: 'BASE', power_kva: 6,
  base_price: 0.21, subscription_price: 15, valid_from: debut, is_active: true,
}
const puissance = {
  power: 9, offer_name: 'Bleu', offer_type: 'BASE',
  fields: { subscription_price: '18', base_price: '0.22' },
}

async function charger(expiree = false) {
  api.getOffers.mockResolvedValue({ success: true, data: [expiree ? { ...offre, valid_to: fin } : offre] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(useAllOffersState, { wrapper })
  await waitFor(() => expect(result.current.filterOfferType).toBe('BASE'))
  return result
}

function editer(valid_from?: string) {
  return render(
    <GroupDateEditor offersInGroup={[{ ...offre, valid_to: fin }]} groupValidFrom={debut} groupValidTo={fin}
      editedOffers={valid_from ? { bleu: { valid_from } } : {}} setEditedOffers={vi.fn()} />
  )
}

function recapitulatif(state: AllOffersState) {
  render(<RecapModal state={{ ...state, showRecapModal: true }} submitAllModifications={vi.fn()} submittingOffers={false} />)
}

async function offresExpirees() {
  const etat = await charger(true)
  act(() => etat.current.setShowExpiredSection(true))
  render(<ExpiredOffersSection state={etat.current} />)
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getProviders.mockResolvedValue({ success: true, data: [{ id: 'edf', name: 'EDF' }] })
    api.getOffers.mockResolvedValue({ success: true, data: [offre] })
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-08-31T22:30:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it('affiche les deux jours de la grille sans badge', () => {
    editer()
    expect.soft(screen.getByTitle('Date de début de validité')).toHaveValue('2026-08-01')
    expect.soft(screen.getByTitle(/^Date de fin de validité/)).toHaveValue('2026-08-31')
    expect(screen.queryByText('Date modifiée')).not.toBeInTheDocument()
  })

  it('ne signale pas le premier août comme une modification', () => {
    editer('2026-08-01')
    expect(screen.queryByText('Date modifiée')).not.toBeInTheDocument()
  })

  it('signale le passage au 31 juillet', () => {
    const { container } = editer('2026-07-31')
    expect(container).toHaveTextContent('Date modifiée')
  })

  it('date la carte et ses info-bulles en lecture', async () => {
    const { current } = await charger(true)
    render(<OfferGroupCard state={current} groupName={current.expiredGroupNames[0]} />)
    const depuis = screen.getByText(/^Depuis le/)
    const jusque = screen.getByText(/^Jusqu'au/)
    expect.soft(depuis).toHaveTextContent('Depuis le 01/08/2026')
    expect.soft(depuis).toHaveAttribute('title', 'Tarif en vigueur depuis le 01/08/2026')
    expect.soft(jusque).toHaveTextContent("Jusqu'au 31/08/2026")
    expect.soft(jusque).toHaveAttribute('title', 'Tarif expiré le 31/08/2026')
  })

  it('affiche le dernier jour de l’offre expirée', async () => {
    await offresExpirees()
    expect(screen.getByText(/^Expiré le/)).toHaveTextContent('Expiré le 31/08/2026')
  })

  it('récapitule les trois dates du remplacement', async () => {
    const etat = await charger()
    act(() => {
      etat.current.setEditedOffers({ bleu: { valid_to: '2026-09-14' } })
      etat.current.setNewPowersData([{ ...puissance, valid_from: '2026-09-15' }])
    })
    recapitulatif(etat.current)
    expect(screen.getByText(/clôturée au/)).toHaveTextContent(
      'grille du 01/08/2026 clôturée au 14/09/2026, remplacée par la grille du 15/09/2026',
    )
  })

  it('récapitule le mois des nouvelles puissances', async () => {
    const etat = await charger()
    act(() => etat.current.setNewPowersData([{ ...puissance, valid_from: '2026-08-01' }]))
    recapitulatif(etat.current)
    expect(screen.getByText(/^Valide depuis/)).toHaveTextContent('Valide depuis août 2026')
  })

  it('récapitule les bornes du groupe historique', async () => {
    const etat = await charger()
    act(() => etat.current.setNewGroups([{
      name: 'Vert', validFrom: '2026-08-01', validTo: '2026-08-31', powers: [puissance],
    }]))
    recapitulatif(etat.current)
    expect(screen.getByText(/2026 →/)).toHaveTextContent('01 août 2026 → 31 août 2026')
  })

  it.each([
    ['X##2026-08-01##active', 'Valide depuis août 2026'],
    ['X##2026-08-01##2026-08-31', 'août 2026 → août 2026'],
  ])('libelle la période du groupe %s', (cle, libelle) => {
    expect(getGroupPeriodLabel(cle)).toBe(libelle)
  })

  it.each([
    ['un type existant', AddNewGroupButton],
    ['un type vide', EmptyTypeMessage],
  ] as const)('crée un groupe au premier septembre pour %s', async (_, Bouton) => {
    const etat = await charger()
    act(() => {
      etat.current.setIsEditMode(true)
      if (Bouton === EmptyTypeMessage) etat.current.setFilterOfferType('TEMPO')
    })
    render(<Bouton state={etat.current} />)
    fireEvent.click(screen.getByRole('button', { name: /Créer un nouveau groupe/ }))
    expect(etat.current.newGroups[0].validFrom).toBe('2026-09-01')
  })

  it('initialise le groupe du type choisi au premier septembre', async () => {
    const etat = await charger()
    // Isoler la création du groupe de la remise à zéro liée au changement de filtre.
    render(<OfferTypeSelector state={{ ...etat.current, isEditMode: true, setFilterOfferType: vi.fn() }} />)
    fireEvent.click(screen.getByText('Tempo'))
    expect(etat.current.newGroups[0].validFrom).toBe('2026-09-01')
  })

  it('date la proposition de fournisseur du premier septembre', async () => {
    api.submitContribution.mockResolvedValue({ success: true, data: { id: 'proposition' } })
    function Formulaire() {
      const state = useAllOffersState()
      return <NewProviderForm state={{ ...state, isAddingProvider: true, isEditMode: true }} />
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={client}><Formulaire /></QueryClientProvider>)
    fireEvent.change(screen.getByPlaceholderText(/OHM Energie/), { target: { value: 'Soleil' } })
    fireEvent.change(screen.getByLabelText(/grille|fiche des prix/i), { target: { value: 'https://example.test/grille.pdf' } })
    fireEvent.click(screen.getByRole('button', { name: 'Proposer le fournisseur' }))
    await waitFor(() => expect(api.submitContribution).toHaveBeenCalledTimes(1))
    expect(api.submitContribution.mock.calls[0][0].valid_from).toBe('2026-09-01')
  })

  it('ajoute une période au premier septembre', () => {
    const onAdd = vi.fn()
    render(<ValidityPeriodManager periods={[]} onAdd={onAdd} onUpdate={vi.fn()} onRemove={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /Ajouter une période/ }))
    expect(onAdd.mock.calls[0][0].validFrom).toBe('2026-09-01')
  })

  it('date la demande de réactivation du premier septembre', async () => {
    api.submitContributionBatch.mockResolvedValue({ success: true })
    await offresExpirees()
    fireEvent.click(screen.getByRole('button', { name: 'Réactiver' }))
    await waitFor(() => expect(api.submitContributionBatch).toHaveBeenCalledTimes(1))
    expect(api.submitContributionBatch.mock.calls[0][0][0].valid_from).toBe('2026-09-01')
  })
})
