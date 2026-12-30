// Un refus de l'API s'affiche avec son message, pas avec celui d'axios (MED-312).
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AxiosError, type AxiosResponse } from 'axios'

const { energyApi, toast } = vi.hoisted(() => ({
  energyApi: { getMyContributions: vi.fn(), deleteContribution: vi.fn(), replyToContribution: vi.fn() },
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/api/energy', () => ({ energyApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))

import MyContributions from '../components/tabs/MyContributions'

const VERROUILLEE = 'Contribution en cours de traitement par une autre demande, réessayez dans quelques instants'

const refusHttp = (status: number, data: unknown) =>
  new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', undefined, undefined, { status, data } as AxiosResponse)

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getMyContributions.mockResolvedValue({
    success: true,
    data: [{
      id: 'a', contribution_type: 'NEW_OFFER', status: 'pending', offer_name: 'Offre a', offer_type: 'BASE',
      existing_provider_name: 'Fournisseur', created_at: '2026-12-30T01:00:00Z', messages: [],
    }],
  })
})

async function supprimer() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><MyContributions /></MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Supprimer cette contribution' }))
  energyApi.getMyContributions.mockClear()
  fireEvent.click(screen.getByRole('button', { name: 'Confirmer' }))
}

describe('Mes contributions : suppression', () => {
  it.each([
    [409, VERROUILLEE],
    [400, 'Seules les contributions en attente ou rejetées peuvent être supprimées'],
  ])('refus %i : affiche le message de l’API et relit la liste', async (status, detail) => {
    energyApi.deleteContribution.mockRejectedValue(refusHttp(status, { detail }))
    await supprimer()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(`Erreur: ${detail}`))
    await waitFor(() => expect(energyApi.getMyContributions).toHaveBeenCalled())
    expect(toast.success).not.toHaveBeenCalled()
  })

  it.each([
    ['une erreur sans détail lisible', refusHttp(502, '<html>Bad Gateway</html>')],
    ['un détail qui n’est pas du texte', refusHttp(422, { detail: [{ msg: 'invalid' }] })],
    ['une panne réseau', new AxiosError('Network Error', 'ERR_NETWORK')],
  ])('%s : affiche une phrase en français', async (_cas, erreur) => {
    energyApi.deleteContribution.mockRejectedValue(erreur)
    await supprimer()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Erreur: Impossible de supprimer la contribution'))
  })

  it('suppression acceptée : confirme', async () => {
    energyApi.deleteContribution.mockResolvedValue({ success: true, data: {} })
    await supprimer()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Contribution supprimée avec succès.'))
    expect(toast.error).not.toHaveBeenCalled()
  })
})
