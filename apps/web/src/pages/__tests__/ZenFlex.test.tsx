import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import ZenFlex from '../ZenFlex'

// MED-33 : page calendrier Zen Flex, mode serveur et mode client (synchro passerelle)
const appMode = vi.hoisted(() => ({ isClientMode: false }))
vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn(), post: vi.fn() } }))
vi.mock('../../hooks/useAppMode', () => ({ useAppMode: () => ({ ...appMode, isServerMode: !appMode.isClientMode, mode: appMode.isClientMode ? 'client' : 'server' }) }))

const TS = '2026-12-05T08:00:00Z'
const DAYS = [
  { date: '2025-11-03', day_type: 'ECO' },
  { date: '2025-12-04', day_type: 'SOBRIETE' },
  { date: '2025-12-05', day_type: 'BONUS' },
  { date: '2026-12-04', day_type: 'SOBRIETE' },
]

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}><ZenFlex /></QueryClientProvider>)
}

beforeEach(() => {
  appMode.isClientMode = false
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path: string) => {
    if (path === 'zen-flex/days') return { success: true, data: DAYS, timestamp: TS }
    if (path === 'zen-flex/today') {
      return { success: true, timestamp: TS, data: { today: { date: '2026-12-05', day_type: 'SOBRIETE' }, tomorrow: { date: '2026-12-06', day_type: null } } }
    }
    if (path === 'sync/zen-flex/status') return { success: true, timestamp: TS, data: { last_sync_at: null, record_count: 4 } }
    throw new Error(`Chemin inattendu : ${path}`)
  })
  vi.mocked(apiClient.post).mockReset().mockResolvedValue({ success: true, timestamp: TS, data: { created: 2, updated: 0, errors: [] } })
})

describe('Page Zen Flex', () => {
  it("affiche aujourd'hui, demain inconnu et les compteurs par saison (1er novembre - 31 octobre)", async () => {
    renderPage()
    expect(await screen.findByText('Saison Zen Flex 2026/2027')).toBeInTheDocument()
    expect(screen.getByText('Saison Zen Flex 2025/2026')).toBeInTheDocument()
    expect(screen.getByText('1 jour Bonus')).toBeInTheDocument()
    expect(screen.getAllByText('1 jour Sobriété')).toHaveLength(2)
    await waitFor(() => expect(screen.getAllByText('Jour Sobriété').length).toBeGreaterThan(1))
    expect(screen.getAllByText('Non publié').length).toBeGreaterThan(1)
    expect(screen.queryByRole('button', { name: /Synchroniser/ })).toBeNull()
    expect(apiClient.get).not.toHaveBeenCalledWith('sync/zen-flex/status')
  })

  it('synchronise depuis la passerelle en mode client', async () => {
    appMode.isClientMode = true
    renderPage()
    const button = await screen.findByRole('button', { name: /Synchroniser/ })
    expect(screen.getByText(/Dernière synchro/)).toBeInTheDocument()
    await userEvent.setup().click(button)
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith('sync/zen-flex/now'))
  })
})
