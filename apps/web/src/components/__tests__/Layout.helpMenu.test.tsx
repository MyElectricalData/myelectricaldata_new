import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, within } from '@testing-library/react'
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

const renderLayout = (mode: 'client' | 'server', route = '/dashboard') => {
  vi.mocked(useAppMode).mockReturnValue({
    mode,
    isClientMode: mode === 'client',
    isServerMode: mode === 'server',
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <HelmetProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[route]}>
          <Layout>
            <div>contenu</div>
          </Layout>
        </MemoryRouter>
      </QueryClientProvider>
    </HelmetProvider>
  )
}

const menus = () => {
  const desktop = document.querySelector<HTMLElement>('aside.hidden.md\\:flex')
  const mobile = document.querySelector<HTMLElement>('aside.md\\:hidden')
  expect(desktop).not.toBeNull()
  expect(mobile).not.toBeNull()
  return [desktop!, mobile!]
}

describe.each(['client', 'server'] as const)('Layout : aide en mode %s', (mode) => {
  beforeEach(() => vi.clearAllMocks())

  it('remplace les anciens liens par Aide dans les deux menus', () => {
    renderLayout(mode)
    for (const menu of menus()) {
      const contenu = within(menu)
      expect(contenu.getByRole('link', { name: /^Aide$/ })).toHaveAttribute('href', '/faq')
      for (const name of ['FAQ Enedis', 'Documentation API', 'Docs Client', 'Docs Serveur']) {
        expect(contenu.queryByRole('link', { name })).not.toBeInTheDocument()
      }
    }
    expect(screen.getAllByRole('link', { name: /^Aide$/ })).toHaveLength(2)
  })

  it('ne propose plus de bouton de thème dans les menus', () => {
    renderLayout(mode)
    for (const menu of menus()) {
      expect(within(menu).queryByRole('button', { name: /Mode clair|Mode sombre/ })).not.toBeInTheDocument()
    }
  })

  it.each(['/faq', '/api-docs', '/api-docs/auth', '/dashboard'])(
    'indique si Aide est actif sur %s', (route) => {
      renderLayout(mode, route)
      const lien = within(menus()[0]).getByRole('link', { name: /^Aide$/ })
      expect(lien).toHaveAttribute('data-tour', 'nav-api-docs')
      if (route === '/dashboard') expect(lien).not.toHaveClass('bg-primary-100')
      else expect(lien).toHaveClass('bg-primary-100')
    }
  )

  it.each([
    ['/faq', 'FAQ Enedis'],
    ['/api-docs', 'Documentation API'],
    ['/api-docs/auth', 'Authentification'],
  ])('affiche les onglets d’aide sur %s', (route, actif) => {
    renderLayout(mode, route)
    const onglets = within(screen.getByRole('navigation', { name: 'Tabs' }))
    expect(onglets.getAllByRole('link').map((lien) => lien.textContent?.trim())).toEqual([
      'FAQ Enedis', 'Documentation API', 'Authentification', mode === 'client' ? 'Docs Client' : 'Docs Serveur',
    ])
    expect(onglets.getByRole('link', { name: actif })).toHaveAttribute('aria-current', 'page')
  })
})
