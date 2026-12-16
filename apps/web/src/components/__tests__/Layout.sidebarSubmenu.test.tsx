import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { HelmetProvider } from 'react-helmet-async'
import Layout from '../Layout'
import { useAppMode } from '@/hooks/useAppMode'

// Constante injectée par le `define` de vite.config.ts, absente de vitest.config.ts
vi.stubGlobal('__APP_VERSION__', 'test')
// jsdom n'implémente pas scrollTo (appelé au changement de page)
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo

const permissions = vi.hoisted(() => ({ canAccessAdmin: false, granted: [] as string[] }))

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))
vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: '1', email: 'test@example.com' }, logout: vi.fn() }),
}))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({
    hasPermission: (resource: string) => permissions.granted.includes(resource),
    hasAction: () => false,
    canAccessAdmin: () => permissions.canAccessAdmin,
    isAdmin: () => permissions.canAccessAdmin,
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

/** Navigation déclenchée hors du menu (équivalent du retour arrière du navigateur). */
function NavigateButton({ to }: { to: string }) {
  const navigate = useNavigate()
  return <button onClick={() => navigate(to)}>aller {to}</button>
}

/** Expose la route courante : prouve qu'un clic sur « Consommation » ne navigue pas. */
function LocationDisplay() {
  return <div data-testid="location">{useLocation().pathname}</div>
}

interface RenderOptions {
  path?: string
  collapsed?: boolean
  server?: boolean
  admin?: boolean
  /** Permissions du rôle (ressources de PermissionRoute) ; défaut : tableau de bord seul si `admin`. */
  grants?: string[]
}

const renderLayout = ({ path = '/dashboard', collapsed = false, server = false, admin = false, grants }: RenderOptions = {}) => {
  localStorage.setItem('sidebarCollapsed', JSON.stringify(collapsed))
  permissions.canAccessAdmin = admin
  permissions.granted = grants ?? (admin ? ['admin_dashboard'] : [])
  vi.mocked(useAppMode).mockReturnValue(
    server
      ? { mode: 'server', isClientMode: false, isServerMode: true }
      : { mode: 'client', isClientMode: true, isServerMode: false }
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <HelmetProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[path]}>
          <Layout>
            <LocationDisplay />
            <NavigateButton to="/dashboard" />
            <NavigateButton to="/consumption_kwh" />
            <NavigateButton to="/consumption_euro" />
          </Layout>
        </MemoryRouter>
      </QueryClientProvider>
    </HelmetProvider>
  )
}

/** Barre latérale desktop (`hidden md:flex`) et menu mobile (`md:hidden`) montrent les mêmes libellés : toujours cibler l'une des deux. */
const desktopAside = () => document.querySelector('aside[class*="md:flex"]') as HTMLElement
const mobileAside = () => document.querySelector('aside[class*="md:hidden"]') as HTMLElement
const desktopNav = () => desktopAside().querySelector('nav') as HTMLElement
const mobileNav = () => mobileAside().querySelector('nav') as HTMLElement

const consumptionToggle = (nav: HTMLElement) => within(nav).getByRole('button', { name: /Consommation/ })
const kwhLink = (nav: HTMLElement) => within(nav).queryByRole('link', { name: 'En kWh' })
const euroLink = (nav: HTMLElement) => within(nav).queryByRole('link', { name: 'En €' })
const currentPath = () => screen.getByTestId('location').textContent

/**
 * MED-157 : sur petit écran, le flyout `absolute left-full` du mode réduit était rogné par
 * `overflow-y-auto` de la nav (qui force aussi `overflow-x: auto`), d'où une barre de défilement
 * horizontale et des libellés tronqués. Le sous-menu Consommation devient un simple déroulant
 * (bascule au clic), et le mode réduit pose directement les deux icônes dans la nav.
 * jsdom ne calcule aucune mise en page : le défilement réel se prouve au navigateur,
 * ici on fixe le contrat de structure (pas de flyout absolu) et de comportement.
 */
describe('Layout : sous-menu Consommation, barre déployée', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('sur une autre page : « Consommation » est un bouton replié, sans liens En kWh / En €', () => {
    renderLayout({ path: '/dashboard' })

    const toggle = consumptionToggle(desktopNav())
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(kwhLink(desktopNav())).toBeNull()
    expect(euroLink(desktopNav())).toBeNull()
  })

  it('le bouton garde data-tour="nav-consumption" (visite guidée)', () => {
    renderLayout({ path: '/dashboard' })

    expect(consumptionToggle(desktopNav())).toHaveAttribute('data-tour', 'nav-consumption')
    expect(desktopAside().querySelectorAll('[data-tour="nav-consumption"]')).toHaveLength(1)
  })

  it('clic sur « Consommation » : affiche En kWh et En € sans changer de page, un second clic replie', () => {
    renderLayout({ path: '/dashboard' })

    fireEvent.click(consumptionToggle(desktopNav()))

    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'true')
    expect(kwhLink(desktopNav())).toHaveAttribute('href', '/consumption_kwh')
    expect(euroLink(desktopNav())).toHaveAttribute('href', '/consumption_euro')
    expect(currentPath()).toBe('/dashboard')

    fireEvent.click(consumptionToggle(desktopNav()))

    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'false')
    expect(kwhLink(desktopNav())).toBeNull()
    expect(euroLink(desktopNav())).toBeNull()
  })

  it('sur /consumption_euro : sous-menu ouvert d\'office, En € repéré comme page courante', () => {
    renderLayout({ path: '/consumption_euro' })

    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'true')
    expect(euroLink(desktopNav())).toHaveClass('bg-primary-100')
    expect(kwhLink(desktopNav())).not.toHaveClass('bg-primary-100')
  })

  it('passer d\'une page Consommation à l\'autre garde le sous-menu ouvert', () => {
    renderLayout({ path: '/consumption_kwh' })

    fireEvent.click(screen.getByRole('button', { name: 'aller /consumption_euro' }))

    expect(currentPath()).toBe('/consumption_euro')
    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'true')
  })

  it('quitter les pages Consommation : le sous-menu se referme', () => {
    renderLayout({ path: '/consumption_euro' })
    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'aller /dashboard' }))

    expect(currentPath()).toBe('/dashboard')
    expect(consumptionToggle(desktopNav())).toHaveAttribute('aria-expanded', 'false')
    expect(kwhLink(desktopNav())).toBeNull()
  })
})

describe('Layout : barre réduite', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('pose directement En kWh et En € dans la nav, avec title et aria-label', () => {
    renderLayout({ path: '/dashboard', collapsed: true })

    const nav = desktopNav()
    expect(kwhLink(nav)).toHaveAttribute('href', '/consumption_kwh')
    expect(euroLink(nav)).toHaveAttribute('href', '/consumption_euro')
    expect(kwhLink(nav)).toHaveAttribute('title', 'En kWh')
    expect(kwhLink(nav)).toHaveAttribute('aria-label', 'En kWh')
    expect(euroLink(nav)).toHaveAttribute('title', 'En €')
    expect(euroLink(nav)).toHaveAttribute('aria-label', 'En €')
  })

  it('les deux liens sont là même sans clic, et l\'icône parent « Consommation » disparaît', () => {
    renderLayout({ path: '/dashboard', collapsed: true })

    const nav = desktopNav()
    expect(within(nav).queryByRole('link', { name: /Consommation/ })).toBeNull()
    expect(within(nav).queryByRole('button', { name: /Consommation/ })).toBeNull()
    expect(within(nav).queryByTitle('Consommation')).toBeNull()
  })

  it('aucun flyout : rien de positionné en absolu dans la nav (cause du défilement horizontal)', () => {
    renderLayout({ path: '/dashboard', collapsed: true })

    expect(desktopNav().querySelector('.absolute')).toBeNull()
    expect(desktopNav().querySelector('[class*="left-full"]')).toBeNull()
  })

  it('page courante repérée sur l\'icône correspondante', () => {
    renderLayout({ path: '/consumption_euro', collapsed: true })

    expect(euroLink(desktopNav())).toHaveClass('bg-primary-100')
    expect(kwhLink(desktopNav())).not.toHaveClass('bg-primary-100')
  })

  it('mode serveur, administrateur : une seule icône vers /admin, sans flyout', () => {
    renderLayout({ path: '/dashboard', collapsed: true, server: true, admin: true })

    const nav = desktopNav()
    expect(within(nav).getByRole('link', { name: /Administration/ })).toHaveAttribute('href', '/admin')
    expect(nav.querySelector('a[href="/admin/users"]')).toBeNull()
    expect(nav.querySelector('a[href="/admin/logs"]')).toBeNull()
    expect(nav.querySelector('.absolute')).toBeNull()
  })

  it('modérateur sans admin_dashboard : l\'icône mène à une page permise, pas à /admin (/forbidden)', () => {
    renderLayout({ path: '/dashboard', collapsed: true, server: true, admin: true, grants: ['contributions'] })

    expect(within(desktopNav()).getByRole('link', { name: /Administration/ })).toHaveAttribute('href', '/admin/contributions')
  })

  it('modérateur sans aucune permission nommée : repli sur Tempo, page ouverte à tout accès admin', () => {
    renderLayout({ path: '/dashboard', collapsed: true, server: true, admin: true, grants: [] })

    expect(within(desktopNav()).getByRole('link', { name: /Administration/ })).toHaveAttribute('href', '/admin/tempo')
  })
})

describe('Layout : administration, barre déployée (garde de non-régression)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  const adminChevron = (nav: HTMLElement) =>
    (within(nav).getByRole('link', { name: /Administration/ }).parentElement as HTMLElement).querySelector('button') as HTMLElement

  it('le chevron déroule les pages d\'administration, comme avant', () => {
    renderLayout({ path: '/dashboard', server: true, admin: true })
    expect(desktopNav().querySelector('a[href="/admin/users"]')).toBeNull()

    fireEvent.click(adminChevron(desktopNav()))

    expect(desktopNav().querySelector('a[href="/admin/users"]')).not.toBeNull()
    expect(desktopNav().querySelector('a[href="/admin/stats"]')).not.toBeNull()
    expect(within(desktopNav()).getByRole('link', { name: /Administration/ })).toHaveAttribute('href', '/admin')
  })

  it('sur /admin/users : sous-menu ouvert d\'office', () => {
    renderLayout({ path: '/admin/users', server: true, admin: true })

    expect(desktopNav().querySelector('a[href="/admin/users"]')).not.toBeNull()
  })
})

describe('Layout : menu mobile, sous-menu Consommation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    document.body.style.overflow = ''
  })

  const openMobileMenu = () => fireEvent.click(screen.getByRole('button', { name: 'Menu' }))
  const isMobileMenuOpen = () => mobileAside().className.includes('translate-x-0')

  it('« Consommation » est un bouton replié qui déroule En kWh et En € sans naviguer ni fermer le menu', () => {
    renderLayout({ path: '/dashboard' })
    openMobileMenu()

    const toggle = consumptionToggle(mobileNav())
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(kwhLink(mobileNav())).toBeNull()

    fireEvent.click(toggle)

    expect(consumptionToggle(mobileNav())).toHaveAttribute('aria-expanded', 'true')
    expect(kwhLink(mobileNav())).toHaveAttribute('href', '/consumption_kwh')
    expect(euroLink(mobileNav())).toHaveAttribute('href', '/consumption_euro')
    expect(currentPath()).toBe('/dashboard')
    expect(isMobileMenuOpen()).toBe(true)

    fireEvent.click(consumptionToggle(mobileNav()))

    expect(consumptionToggle(mobileNav())).toHaveAttribute('aria-expanded', 'false')
    expect(kwhLink(mobileNav())).toBeNull()
  })

  it('un lien du sous-menu navigue et ferme le menu', () => {
    renderLayout({ path: '/dashboard' })
    openMobileMenu()
    fireEvent.click(consumptionToggle(mobileNav()))

    fireEvent.click(euroLink(mobileNav()) as HTMLElement)

    expect(currentPath()).toBe('/consumption_euro')
    expect(isMobileMenuOpen()).toBe(false)
  })
})
