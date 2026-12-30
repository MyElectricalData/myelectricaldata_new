import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const { energyApi } = vi.hoisted(() => ({
  energyApi: {
    getContributionStats: vi.fn(),
    getPendingContributions: vi.fn(),
    getContributionMessages: vi.fn(),
    bulkApproveContributions: vi.fn(),
    bulkRejectContributions: vi.fn(),
  },
}))
vi.mock('@/api/energy', () => ({ energyApi }))

import Contributions from '@/pages/Admin/Contributions'

interface Bilan {
  processed: number
  skipped: number
  errors?: { contribution_id: string, error: string }[] | null
}

const contribution = (id: string) => ({
  id, contributor_email: 'auteur@example.test', contribution_type: 'NEW_OFFER', status: 'pending',
  offer_name: `Offre ${id}`, offer_type: 'BASE', provider_name: 'Fournisseur',
  price_sheet_url: 'https://example.test/tarifs.pdf', created_at: '2026-12-30T01:00:00Z',
})

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getContributionMessages.mockResolvedValue({ success: true, data: [] })
})

describe.each([
  { action: 'Approuver', verbe: 'approuvée', decider: energyApi.bulkApproveContributions },
  { action: 'Rejeter', verbe: 'rejetée', decider: energyApi.bulkRejectContributions },
])('$action en lot', ({ action, verbe, decider }) => {
  async function bilan(data: Bilan) {
    const ids = data.processed + data.skipped === 1 ? ['b'] : ['a', 'b', 'c']
    energyApi.getContributionStats.mockResolvedValue({ success: true, data: { pending_count: ids.length } })
    energyApi.getPendingContributions.mockResolvedValue({ success: true, data: ids.map(contribution) })
    decider.mockResolvedValue({ success: true, data })

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={client}><Contributions /></QueryClientProvider>)
    fireEvent.click(await screen.findByText(/Sélectionner tout/))
    fireEvent.click(screen.getByRole('button', { name: action }))
    if (action === 'Rejeter') {
      fireEvent.change(screen.getByRole('textbox', { name: '' }), { target: { value: 'Doublon' } })
      fireEvent.click(screen.getByRole('button', { name: 'Confirmer le rejet' }))
    }
    return screen.findByRole('status')
  }

  it.each([
    { processed: 2, skipped: 1, echecs: ['b'], ignorees: 0 },
    { processed: 1, skipped: 2, echecs: ['b'], ignorees: 1 },
    { processed: 0, skipped: 1, echecs: ['b'], ignorees: 0 },
    { processed: 1, skipped: 2, echecs: ['b', 'c'], ignorees: 0 },
  ])('traitées $processed, ignorées $ignorees, en échec $echecs', async ({ processed, skipped, echecs, ignorees }) => {
    const errors = echecs.map(contribution_id => ({ contribution_id, error: 'Traitement impossible' }))
    const avis = await bilan({ processed, skipped, errors })
    if (processed === 0) expect(avis).toHaveClass('bg-red-50')
    if (processed === 2) expect(avis).toHaveTextContent(`2 contributions ${verbe}s`)
    if (processed === 1) expect(avis).toHaveTextContent(`1 contribution ${verbe}`)
    expect(avis).toHaveTextContent(`${echecs.length} en échec, toujours en attente`)
    if (ignorees) expect(avis).toHaveTextContent(/\b1 ignorée(?!s)/i)
    else expect(avis).not.toHaveTextContent(/ignorée/i)
  })

  it.each([
    { cas: 'nul', champs: { errors: null } },
    { cas: 'absent', champs: {} },
  ])('conserve le bilan si le champ errors est $cas', async ({ champs }) => {
    const avis = await bilan({ processed: 2, skipped: 1, ...champs })
    expect(within(avis).getByText(`2 contributions ${verbe}s, 1 ignorée (déjà traitée ou invalide).`)).toBeInTheDocument()
  })
})
