import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { HelmetProvider } from 'react-helmet-async'
import Layout from '../Layout'
import { useAppMode } from '@/hooks/useAppMode'

// Constante injectée par le `define` de vite.config.ts, absente de vitest.config.ts
vi.stubGlobal('__APP_VERSION__', 'test')
// jsdom n'implémente pas scrollTo (appelé au changement de page)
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

const PASSERELLE_URL = 'https://www.v2.myelectricaldata.fr/dashboard'

const renderLayout = (mode: 'client' | 'server') => {
  vi.mocked(useAppMode).mockReturnValue({
    mode,
    isClientMode: mode === 'client',
    isServerMode: mode === 'server',
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <HelmetProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/dashboard']}>
          <Layout>
            <div>contenu</div>
          </Layout>
        </MemoryRouter>
      </QueryClientProvider>
    </HelmetProvider>
  )
}

describe('Layout : navigation vers le simulateur', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('mode client : ouvre le simulateur dans le même onglet depuis les deux menus', () => {
    renderLayout('client')

    const links = screen.getAllByRole('link', { name: /Simulateur/ })
    expect(links).toHaveLength(2)
    for (const link of links) {
      expect(link).toHaveAttribute('href', '/simulator')
      expect(link).not.toHaveAttribute('target')
    }
  })

  it('mode client : expose la cible du simulateur pour la visite guidée', () => {
    renderLayout('client')

    expect(document.querySelector('[data-tour="nav-simulator"]')).not.toBeNull()
  })

  it('mode client : masque le lien Contribuer dans les deux menus', () => {
    renderLayout('client')

    expect(screen.queryAllByRole('link', { name: /^Contribuer/ })).toHaveLength(0)
    expect(document.querySelector('a[href="/contribute"]')).toBeNull()
  })

  it('mode serveur : conserve les liens Simulateur et Contribuer dans les deux menus', () => {
    renderLayout('server')

    const simulatorLinks = screen.getAllByRole('link', { name: /Simulateur/ })
    expect(simulatorLinks).toHaveLength(2)
    for (const link of simulatorLinks) {
      expect(link).toHaveAttribute('href', '/simulator')
    }

    const contributeLinks = screen.getAllByRole('link', { name: /Contribuer/ })
    expect(contributeLinks).toHaveLength(2)
    for (const link of contributeLinks) {
      expect(link).toHaveAttribute('href', '/contribute')
    }
  })
})
