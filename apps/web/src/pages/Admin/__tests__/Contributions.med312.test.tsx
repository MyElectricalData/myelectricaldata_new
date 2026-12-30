import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const { energyApi } = vi.hoisted(() => ({
  energyApi: {
    getContributionStats: vi.fn(),
    getPendingContributions: vi.fn(),
    getContributionMessages: vi.fn(),
    approveContribution: vi.fn(),
    rejectContribution: vi.fn(),
    requestContributionInfo: vi.fn(),
    bulkApproveContributions: vi.fn(),
    bulkRejectContributions: vi.fn(),
  },
}))
vi.mock('@/api/energy', () => ({ energyApi }))

import Contributions from '@/pages/Admin/Contributions'

const contribution = (id: string) => ({
  id, contributor_email: 'auteur@example.test', contribution_type: 'NEW_OFFER', status: 'pending',
  offer_name: `Offre ${id}`, offer_type: 'BASE', provider_name: 'Fournisseur',
  price_sheet_url: 'https://example.test/tarifs.pdf', created_at: '2026-12-30T01:00:00Z',
})
const VERROUILLEE = 'Contribution en cours de traitement par une autre demande, réessayez dans quelques instants'
const refus = (code: string, message: string) => ({ success: false, error: { code, message } })
const lot = (processed: number, skipped: number) => ({ success: true, data: { processed, skipped } })

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getContributionStats.mockResolvedValue({ success: true, data: { pending_count: 3 } })
  energyApi.getPendingContributions.mockResolvedValue({ success: true, data: ['a', 'b', 'c'].map(contribution) })
  energyApi.getContributionMessages.mockResolvedValue({ success: true, data: [] })
})

async function ouvrir() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Contributions /></QueryClientProvider>)
  await screen.findByText('Offre a')
  energyApi.getPendingContributions.mockClear()
}

const bouton = (name: string | RegExp) => screen.getByRole('button', { name })

async function deciderUne(action: RegExp) {
  await ouvrir()
  fireEvent.click(screen.getByText('Offre a'))
  fireEvent.click(await screen.findByRole('button', { name: action }))
}

async function deciderLot(action: string) {
  await ouvrir()
  fireEvent.click(screen.getByText(/Sélectionner tout/))
  fireEvent.click(bouton(action))
}

async function rejeterLot() {
  await deciderLot('Rejeter')
  fireEvent.change(screen.getByRole('textbox', { name: '' }), { target: { value: 'Doublon' } })
  fireEvent.click(bouton('Confirmer le rejet'))
}

describe('Refus de l’API sur une contribution', () => {
  it('approbation : affiche le message et relit la liste', async () => {
    energyApi.approveContribution.mockResolvedValue(refus('CONTRIBUTION_LOCKED', VERROUILLEE))
    await deciderUne(/^Approuver/)
    fireEvent.click(bouton('Confirmer'))
    expect(await screen.findByRole('status')).toHaveTextContent(VERROUILLEE)
    await waitFor(() => expect(energyApi.getPendingContributions).toHaveBeenCalled())
  })

  it('rejet : affiche le message, jamais « Contribution rejetée. »', async () => {
    energyApi.rejectContribution.mockResolvedValue(refus('INVALID_STATUS', 'Contribution already reviewed'))
    await deciderUne(/^Rejeter/)
    fireEvent.change(screen.getByRole('textbox', { name: '' }), { target: { value: 'Doublon' } })
    fireEvent.click(bouton('Confirmer le rejet'))
    expect(await screen.findByRole('status')).toHaveTextContent('Contribution already reviewed')
    expect(screen.queryByText('Contribution rejetée.')).toBeNull()
    await waitFor(() => expect(energyApi.getPendingContributions).toHaveBeenCalled())
  })

  it('demande d’information : affiche le message', async () => {
    energyApi.requestContributionInfo.mockResolvedValue(refus('NOT_FOUND', 'Contribution not found'))
    await deciderUne(/^Infos/)
    fireEvent.change(screen.getByRole('textbox', { name: '' }), { target: { value: 'Quelle puissance ?' } })
    fireEvent.click(bouton('Envoyer la demande'))
    expect(await screen.findByRole('status')).toHaveTextContent('Contribution not found')
    await waitFor(() => expect(energyApi.getPendingContributions).toHaveBeenCalled())
  })
})

describe('Bilan d’un lot', () => {
  it('approbation : compte ce que l’API a traité et ignoré, pas la sélection', async () => {
    energyApi.bulkApproveContributions.mockResolvedValue(lot(2, 1))
    await deciderLot('Approuver')
    expect(await screen.findByRole('status')).toHaveTextContent('2 contributions approuvées, 1 ignorée (déjà traitée ou invalide).')
    expect(screen.queryByText(/sélectionnée/)).toBeNull()
  })

  it('approbation : lot entièrement traité, sans mention d’ignorée', async () => {
    energyApi.bulkApproveContributions.mockResolvedValue(lot(3, 0))
    await deciderLot('Approuver')
    expect((await screen.findByRole('status')).textContent).toContain('3 contributions approuvées.')
  })

  it('approbation : rien de traité s’affiche en erreur', async () => {
    energyApi.bulkApproveContributions.mockResolvedValue(lot(0, 3))
    await deciderLot('Approuver')
    const avis = await screen.findByRole('status')
    expect(avis).toHaveTextContent('Aucune contribution approuvée, 3 ignorées (déjà traitées ou invalides).')
    expect(avis.className).toContain('bg-red-50')
  })

  it('approbation refusée : affiche le message et garde la sélection pour réessayer', async () => {
    energyApi.bulkApproveContributions.mockResolvedValue(refus('CONTRIBUTION_LOCKED', VERROUILLEE))
    await deciderLot('Approuver')
    expect(await screen.findByRole('status')).toHaveTextContent(VERROUILLEE)
    expect(screen.getByText('3 sélectionnées')).toBeInTheDocument()
  })

  it('rejet : compte ce que l’API a traité et ignoré', async () => {
    energyApi.bulkRejectContributions.mockResolvedValue(lot(1, 2))
    await rejeterLot()
    expect(await screen.findByRole('status')).toHaveTextContent('1 contribution rejetée, 2 ignorées (déjà traitées ou invalides).')
  })

  it('rejet refusé : affiche le message', async () => {
    energyApi.bulkRejectContributions.mockResolvedValue(refus('CONTRIBUTION_LOCKED', VERROUILLEE))
    await rejeterLot()
    expect(await screen.findByRole('status')).toHaveTextContent(VERROUILLEE)
  })
})
