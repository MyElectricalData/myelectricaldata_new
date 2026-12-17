import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { HelmetProvider } from 'react-helmet-async'
import Layout from '../Layout'
import { useAppMode } from '@/hooks/useAppMode'
import { debugApi } from '@/api/debug'

// MED-251 : bouton GitHub en bas de la barre latérale (bureau ET mobile), deux modes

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

const renderLayout = (mode: 'client' | 'server') => {
  vi.mocked(useAppMode).mockReturnValue({ mode, isClientMode: mode === 'client', isServerMode: mode === 'server' })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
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
  return userEvent.setup()
}

const menus = () => {
  const desktop = document.querySelector<HTMLElement>('aside.hidden.md\\:flex')
  const mobile = document.querySelector<HTMLElement>('aside.md\\:hidden')
  expect(desktop).not.toBeNull()
  expect(mobile).not.toBeNull()
  return [desktop!, mobile!]
}

describe.each(['client', 'server'] as const)('Layout : bouton GitHub en mode %s', (mode) => {
  beforeEach(() => vi.clearAllMocks())

  it('est présent dans le menu bureau et dans le menu mobile, une fois chacun', () => {
    renderLayout(mode)
    for (const menu of menus()) {
      expect(within(menu).getAllByRole('button', { name: /GitHub/i })).toHaveLength(1)
    }
    expect(screen.getAllByRole('button', { name: /GitHub/i })).toHaveLength(2)
  })

  it('est rangé dans le bloc Aide (en bas de la barre), à côté du lien Aide', () => {
    renderLayout(mode)
    for (const menu of menus()) {
      const aide = within(menu).getByRole('link', { name: /^Aide$/ })
      const github = within(menu).getByRole('button', { name: /GitHub/i })
      expect(github.parentElement).toBe(aide.parentElement)
    }
  })

  it('n’est pas un lien : il ouvre le popup, il ne quitte pas l’application', () => {
    renderLayout(mode)
    expect(screen.queryByRole('link', { name: /GitHub/i })).not.toBeInTheDocument()
  })

  it('n’ouvre aucun popup ni ne collecte rien avant le clic', () => {
    renderLayout(mode)
    expect(screen.queryByRole('dialog', { name: /Signaler un problème/i })).not.toBeInTheDocument()
    expect(debugApi.getReport).not.toHaveBeenCalled()
  })

  it.each([0, 1])('le clic (menu %i) ouvre le popup de signalement, qui se ferme', async (index) => {
    const user = renderLayout(mode)

    await user.click(within(menus()[index]).getByRole('button', { name: /GitHub/i }))

    const popup = await screen.findByRole('dialog', { name: /Signaler un problème/i })
    expect(popup).toBeInTheDocument()
    expect(within(popup).getAllByRole('link').length).toBeGreaterThanOrEqual(7)

    await user.click(within(popup).getByRole('button', { name: /Fermer/i }))
    expect(screen.queryByRole('dialog', { name: /Signaler un problème/i })).not.toBeInTheDocument()
  })
})
