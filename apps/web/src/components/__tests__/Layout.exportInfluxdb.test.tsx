// MED-227 : libellé InfluxDB dans les menus d'export du mode client.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { HelmetProvider } from 'react-helmet-async'
import Layout from '../Layout'
import { useAppMode } from '@/hooks/useAppMode'

vi.stubGlobal('__APP_VERSION__', 'test')
window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: '1', email: 'test@example.com' }, logout: vi.fn() }) }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({
  hasPermission: () => false, hasAction: () => false, canAccessAdmin: () => false,
  isAdmin: () => false, isModerator: () => false, isVisitor: () => false,
}) }))
vi.mock('@/api/energy', () => ({ energyApi: {
  getUnreadContributionsCount: vi.fn().mockResolvedValue({ success: true, data: { unread_count: 0 } }),
  getContributionStats: vi.fn().mockResolvedValue({ success: true, data: {} }),
} }))
vi.mock('@/api/admin', () => ({ adminApi: {
  clearAllConsumptionCache: vi.fn(), getAllSharedPdls: vi.fn().mockResolvedValue({ success: true, data: [] }),
} }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn().mockResolvedValue({ success: true, data: [] }) } }))
vi.mock('@/api/info', () => ({ infoApi: { getInfo: vi.fn().mockResolvedValue({}) } }))

function afficherLayout(mode: 'client' | 'server', replie = false) {
  localStorage.setItem('sidebarCollapsed', JSON.stringify(replie))
  vi.mocked(useAppMode).mockReturnValue({ mode, isClientMode: mode === 'client', isServerMode: mode === 'server' })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<HelmetProvider><QueryClientProvider client={client}>
    <MemoryRouter initialEntries={['/dashboard']}><Layout><div>contenu</div></Layout></MemoryRouter>
  </QueryClientProvider></HelmetProvider>)
}
beforeEach(() => { vi.clearAllMocks(); localStorage.clear() })

describe('Menu d’export VictoriaMetrics et InfluxDB', () => {
  it('nomme InfluxDB dans les liens latéral et mobile en mode client', () => {
    afficherLayout('client')
    const liens = screen.getAllByRole('link', { name: /VictoriaMetrics\s+et InfluxDB/ })
    expect(liens).toHaveLength(2)
    for (const lien of liens) expect(lien).toHaveAttribute('href', '/victoriametrics')
    const lateral = document.querySelector('aside[class*="md:flex"]') as HTMLElement
    const mobile = document.querySelector('aside[class*="md:hidden"]') as HTMLElement
    expect(within(lateral).getByRole('link', { name: /VictoriaMetrics\s+et InfluxDB/ })).toHaveAttribute('href', '/victoriametrics')
    expect(within(mobile).getByRole('link', { name: /VictoriaMetrics\s+et InfluxDB/ })).toHaveAttribute('href', '/victoriametrics')
  })

  it('affiche le titre complet dans la barre latérale repliée', () => {
    afficherLayout('client', true)
    const lateral = document.querySelector('aside[class*="md:flex"]') as HTMLElement
    const lien = within(lateral).getByRole('link', { name: 'VictoriaMetrics et InfluxDB' })
    expect(lien).toHaveAttribute('href', '/victoriametrics')
    expect(lien).toHaveAttribute('title', 'VictoriaMetrics et InfluxDB')
  })

  it('ne propose aucun lien vers VictoriaMetrics en mode serveur', () => {
    afficherLayout('server')
    expect(screen.getAllByRole('link', { name: /^Aide$/ })).toHaveLength(2)
    expect(document.querySelector('a[href="/victoriametrics"]')).toBeNull()
  })
})
