import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { HelmetProvider } from 'react-helmet-async'
import Layout from '../Layout'
import { useAppMode } from '@/hooks/useAppMode'

vi.stubGlobal('__APP_VERSION__', 'test')
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))
vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: '1', email: 'test@example.com' }, logout: vi.fn() }),
}))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({
    hasPermission: () => false,
    hasAction: () => false,
    canAccessAdmin: () => false,
    isAdmin: () => false,
    isModerator: () => false,
    isVisitor: () => false,
  }),
}))
vi.mock('@/api/energy', () => ({
  energyApi: {
    getUnreadContributionsCount: vi.fn().mockResolvedValue({ success: true, data: { unread_count: 0 } }),
    getContributionStats: vi.fn().mockResolvedValue({ success: true, data: {} }),
  },
}))
vi.mock('@/api/admin', () => ({
  adminApi: {
    clearAllConsumptionCache: vi.fn(),
    getAllSharedPdls: vi.fn().mockResolvedValue({ success: true, data: [] }),
  },
}))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn().mockResolvedValue({ success: true, data: [] }) } }))
vi.mock('@/api/info', () => ({ infoApi: { getInfo: vi.fn().mockResolvedValue({}) } }))
vi.mock('@/api/debug', () => ({
  debugApi: {
    getReport: vi.fn().mockResolvedValue({ success: true, data: { text: 'rapport' } }),
    getAdminSharing: vi.fn().mockResolvedValue({ success: true, data: { enabled: false } }),
    setAdminSharing: vi.fn(),
  },
}))

const liste = vi.hoisted(() => vi.fn())
vi.mock('@/api/announcements', () => ({ announcementsApi: { list: liste } }))

describe.each(['client', 'server'] as const)('Annonces du Layout en mode %s', (mode) => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    vi.mocked(useAppMode).mockReturnValue({ mode, isClientMode: mode === 'client', isServerMode: mode === 'server' })
  })

  it('affiche le bandeau de la passerelle avec le contenu de la page', async () => {
    const message = {
      id: 42, title: 'Fin de support', body: 'Installez la nouvelle version.',
      severity: 'end_of_support', link: null, revision: 1,
    }
    liste.mockResolvedValue({ success: true, data: { announcements: [message] } })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <HelmetProvider>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/dashboard']}>
            <Layout>
              <div>Contenu de la page</div>
            </Layout>
          </MemoryRouter>
        </QueryClientProvider>
      </HelmetProvider>
    )
    expect(screen.getByText('Contenu de la page')).toBeInTheDocument()
    const bandeau = await screen.findByTestId('announcement')
    expect(liste).toHaveBeenCalledTimes(1)
    expect(bandeau).toHaveAttribute('data-severity', message.severity)
    expect(within(bandeau).getByText(message.title)).toBeVisible()
    expect(within(bandeau).getByText(message.body)).toBeVisible()
  })
})
