import { describe, it, expect, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import HelpTabs from '../HelpTabs'
import { useAppMode } from '@/hooks/useAppMode'

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))

describe.each(['client', 'server'] as const)('HelpTabs : mode %s', (mode) => {
  it.each([
    ['/faq', 'FAQ Enedis'],
    ['/api-docs', 'Documentation API'],
    ['/api-docs/auth', 'Authentification'],
  ])('affiche les liens et sélectionne uniquement l’onglet de %s', (route, actif) => {
    vi.mocked(useAppMode).mockReturnValue({ mode, isClientMode: mode === 'client', isServerMode: mode === 'server' })
    render(<MemoryRouter initialEntries={[route]}><HelpTabs /></MemoryRouter>)

    const onglets = within(screen.getByRole('navigation', { name: 'Tabs' }))
    const liens = onglets.getAllByRole('link')
    const noms = ['FAQ Enedis', 'Documentation API', 'Authentification', mode === 'client' ? 'Docs Client' : 'Docs Serveur']
    expect(liens.map((lien) => lien.textContent?.trim())).toEqual(noms)
    for (const [index, chemin] of ['/faq', '/api-docs', '/api-docs/auth'].entries()) {
      expect(liens[index]).toHaveAttribute('href', chemin)
      if (noms[index] === actif) expect(liens[index]).toHaveAttribute('aria-current', 'page')
      else expect(liens[index]).not.toHaveAttribute('aria-current', 'page')
    }
    expect(liens[3]).toHaveAttribute('href', `https://myelectricaldata.github.io/myelectricaldata_new/${mode === 'client' ? 'local-client' : 'server-mode'}/`)
    expect(liens[3]).toHaveAttribute('target', '_blank')
    expect(liens[3].getAttribute('rel')).toContain('noopener')
    expect(liens[3]).not.toHaveAttribute('aria-current', 'page')
  })
})
