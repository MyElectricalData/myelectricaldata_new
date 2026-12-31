import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const { energyApi } = vi.hoisted(() => ({
  energyApi: {
    getContributionStats: vi.fn(),
    getPendingContributions: vi.fn(),
    getContributionMessages: vi.fn(),
  },
}))
vi.mock('@/api/energy', () => ({ energyApi }))

import Contributions from '@/pages/Admin/Contributions'

const lecture = {
  source_read_on: '2026-12-05',
  source_sha256: '0123456789abcdef'.repeat(4),
  offer_url: 'https://example.test/vente',
}
const mention = /déclarées par le contributeur/i
const page = { name: "Page de l'offre" }

beforeEach(() => {
  vi.clearAllMocks()
  energyApi.getContributionStats.mockResolvedValue({ success: true, data: { pending_count: 1 } })
  energyApi.getContributionMessages.mockResolvedValue({ success: true, data: [] })
})

async function ouvrir(champs: Record<string, string | null>) {
  const contribution = {
    id: 'a', contributor_email: 'auteur@example.test', contribution_type: 'NEW_OFFER', status: 'pending',
    offer_name: 'Azur', offer_type: 'BASE', price_sheet_url: 'https://example.test/tarifs.pdf',
    created_at: '2026-12-30T01:00:00Z', ...champs,
  }
  energyApi.getPendingContributions.mockResolvedValue({ success: true, data: [contribution] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><Contributions /></QueryClientProvider>)
  fireEvent.click(await screen.findByText('Azur'))
  expect(await screen.findByRole('link', { name: 'Fiche des prix' })).toHaveAttribute('href', contribution.price_sheet_url)
}

describe('Relecture de la source des prix', () => {
  it('affiche la date, l’empreinte entière, leur provenance et la page de vente', async () => {
    await ouvrir(lecture)
    expect(screen.getByText('05/12/2026', { exact: false })).toBeVisible()
    expect(screen.getByText(lecture.source_sha256, { exact: false })).toBeVisible()
    expect(screen.getByText(mention)).toBeVisible()
    const lien = screen.getByRole('link', page)
    expect(lien).toBeVisible()
    expect(lien).toHaveAttribute('href', lecture.offer_url)
  })

  it('ne prête aucune déclaration à une contribution sans source renseignée', async () => {
    await ouvrir({ source_read_on: null, source_sha256: null, offer_url: null })
    expect(document.body).not.toHaveTextContent(/date de lecture|lue? le \d{2}\/\d{2}\/\d{4}|SHA-?256|[a-f0-9]{64}/i)
    expect(document.body).not.toHaveTextContent(mention)
    expect(screen.queryByRole('link', page)).toBeNull()
  })
})
