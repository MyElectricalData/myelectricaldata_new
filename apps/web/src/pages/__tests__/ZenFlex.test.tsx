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

let days = DAYS
let tomorrowType: string | null = null

beforeEach(() => {
  days = DAYS
  tomorrowType = null
  appMode.isClientMode = false
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path: string) => {
    if (path === 'zen-flex/days') return { success: true, data: days, timestamp: TS }
    if (path === 'zen-flex/today') {
      return { success: true, timestamp: TS, data: { today: { date: '2026-12-05', day_type: 'SOBRIETE' }, tomorrow: { date: '2026-12-06', day_type: tomorrowType } } }
    }
    if (path === 'sync/zen-flex/status') return { success: true, timestamp: TS, data: { last_sync_at: null, record_count: 4 } }
    throw new Error(`Chemin inattendu : ${path}`)
  })
  vi.mocked(apiClient.post).mockReset().mockResolvedValue({ success: true, timestamp: TS, data: { created: 2, updated: 0, errors: [] } })
})

describe('Page Zen Flex', () => {
  it("affiche aujourd'hui, demain inconnu et les compteurs par année civile", async () => {
    renderPage()
    expect(await screen.findByText('Calendrier Zen Flex 2026')).toBeInTheDocument()
    expect(screen.getByText('Calendrier Zen Flex 2025')).toBeInTheDocument()
    expect(screen.getByText('1 jour Bonus')).toBeInTheDocument()
    // 2026 : le 04/12 du calendrier et le 05/12, connu par la requête du jour seulement
    expect(await screen.findByText('2 jours Sobriété')).toBeInTheDocument()
    expect(screen.getAllByText('1 jour Sobriété')).toHaveLength(1)
    await waitFor(() => expect(screen.getAllByText('Jour Sobriété').length).toBeGreaterThan(1))
    expect(screen.getAllByText('Non publié').length).toBeGreaterThan(1)
    expect(screen.queryByRole('button', { name: /Synchroniser/ })).toBeNull()
    expect(apiClient.get).not.toHaveBeenCalledWith('sync/zen-flex/status')
  })

  it("masque les jours restants tant que le calendrier de l'année est incomplet", async () => {
    renderPage()
    expect(await screen.findByText(/Calendrier 2026 incomplet/)).toBeInTheDocument()
    expect(screen.getAllByText('?')).toHaveLength(2)
  })

  it("affiche les jours Sobriété et Éco restants de l'année civile", async () => {
    days = Array.from({ length: 339 }, (_, n) => {
      const date = new Date(Date.UTC(2026, 0, 1 + n)).toISOString().slice(0, 10)
      return { date, day_type: n < 6 ? 'SOBRIETE' : 'ECO' }
    })
    renderPage()
    // 05/12/2026 : 26 jours à venir, 14 jours Sobriété et 12 jours Éco restants
    await waitFor(() => expect(screen.getByText('Jours Sobriété restants').nextSibling).toHaveTextContent('14'))
    expect(screen.getByText('Jours Éco restants').nextSibling).toHaveTextContent('12')
    expect(screen.queryByText(/incomplet/)).toBeNull()
  })

  it('déduit demain Sobriété dès sa publication, même absent du calendrier déjà chargé', async () => {
    // Calendrier chargé avant l'annonce : complet jusqu'au 05/12, 19 jours Sobriété
    days = Array.from({ length: 339 }, (_, n) => {
      const date = new Date(Date.UTC(2026, 0, 1 + n)).toISOString().slice(0, 10)
      return { date, day_type: n < 19 ? 'SOBRIETE' : 'ECO' }
    })
    tomorrowType = 'SOBRIETE'
    renderPage()
    await waitFor(() => expect(screen.getByText('Jours Sobriété restants').nextSibling).toHaveTextContent(/^0$/))
    expect(screen.getByText('Jours Éco restants').nextSibling).toHaveTextContent(/^25$/)
    expect(screen.getByText('20 jours Sobriété')).toBeInTheDocument()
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
