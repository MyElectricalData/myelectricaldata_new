import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { createTestQueryClient } from './test-helpers'

const { energyApi, toast } = vi.hoisted(() => ({
  energyApi: {
    getProviders: vi.fn(),
    getOffers: vi.fn(),
    submitContributionBatch: vi.fn(),
    bulkApproveContributions: vi.fn(),
  },
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/api/energy', () => ({ energyApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn(async () => []) } }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: () => true, isModerator: () => false }),
}))

import { useAllOffersState } from '../hooks/useAllOffersState'
import { useOfferSubmission } from '../hooks/useOfferSubmission'

const ids = ['a', 'b', 'c']
const fournisseurs = ids.map(id => ({ id: `f-${id}`, name: `Fournisseur ${id}` }))

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getProviders.mockResolvedValue({ success: true, data: fournisseurs })
  energyApi.getOffers.mockResolvedValue({ success: true, data: [] })
  energyApi.submitContributionBatch.mockResolvedValue({
    success: true, data: { created: 3, contribution_ids: ids, errors: 0 },
  })
})

async function appliquer(processed: number, echecs: string[], ignorees = 0) {
  const errors = echecs.map(contribution_id => ({ contribution_id, error: 'Traitement impossible' }))
  energyApi.bulkApproveContributions.mockResolvedValue({
    success: true, data: { processed, skipped: echecs.length + ignorees, errors: errors.length ? errors : null },
  })

  const client = createTestQueryClient()
  const { result } = renderHook(function useSuppression() {
    const etat = useAllOffersState()
    return { etat, envoi: useOfferSubmission(etat) }
  }, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  })
  await waitFor(() => expect(result.current.etat.sortedProviders).toHaveLength(3))
  act(() => result.current.etat.setProvidersToRemove(fournisseurs.map(f => f.id)))
  await act(async () => { await result.current.envoi.submitAllModifications(true) })
  expect(energyApi.bulkApproveContributions).toHaveBeenCalledWith(ids)
}

describe('Appliquer directement', () => {
  it('ne signale aucun succès si les trois modifications échouent', async () => {
    await appliquer(0, ids)
    expect.soft(toast.success).not.toHaveBeenCalled()
    expect(toast.error.mock.calls[0]?.[0]).toMatch(/\b3\b\D*\bnon\s+appliquée/i)
  })

  it('distingue deux modifications appliquées et une non appliquée', async () => {
    await appliquer(2, ['b'])
    expect(toast.success.mock.calls[0]?.[0]).toMatch(/\b2\b\D*\bappliquée/i)
    for (const [message] of toast.success.mock.calls) expect(message).not.toMatch(/\b3\b|non\s+appliquée/i)
    expect(toast.error.mock.calls[0]?.[0]).toMatch(/\b1\b\D*\bnon\s+appliquée/i)
  })

  it('ne dit pas « non appliquée » d\'une contribution déjà approuvée par quelqu\'un d\'autre', async () => {
    await appliquer(2, [], 1)
    expect(toast.success.mock.calls[0]?.[0]).toMatch(/\b2\b\D*\bappliquée/i)
    expect(toast.error).not.toHaveBeenCalled()
    expect(toast.warning.mock.calls[0]?.[0]).toMatch(/\b1\b\D*\bignorée.*déjà traitée/i)
  })

  it('sépare les échecs des contributions ignorées', async () => {
    await appliquer(1, ['b'], 1)
    expect(toast.error.mock.calls[0]?.[0]).toMatch(/\b1\b\D*\bnon\s+appliquée/i)
    expect(toast.warning.mock.calls[0]?.[0]).toMatch(/\b1\b\D*\bignorée/i)
  })

  it('annonce les trois modifications appliquées sans erreur', async () => {
    await appliquer(3, [])
    expect(toast.success.mock.calls[0]?.[0]).toMatch(/\b3\b\D*\bappliquée/i)
    expect(toast.error).not.toHaveBeenCalled()
    expect(toast.warning).not.toHaveBeenCalled()
  })
})
