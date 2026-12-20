import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { ContributeLink } from '../ContributeLink'
import { useAppMode } from '@/hooks/useAppMode'

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))

const renderLink = (mode: 'client' | 'server') => {
  vi.mocked(useAppMode).mockReturnValue({
    mode,
    isClientMode: mode === 'client',
    isServerMode: mode === 'server',
  })
  return render(
    <MemoryRouter>
      <ContributeLink />
    </MemoryRouter>
  )
}

describe('Lien de contribution au simulateur', () => {
  it('mode client : ouvre la contribution aux offres dans un nouvel onglet', () => {
    renderLink('client')

    const link = screen.getByRole('link', { name: 'Contribuez au simulateur' })
    expect(link).toHaveAttribute('href', 'https://www.v2.myelectricaldata.fr/contribute/offers')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link.getAttribute('rel')?.split(/\s+/)).toContain('noopener')
  })

  it('mode serveur : ouvre la page de contribution du portail dans le même onglet', () => {
    renderLink('server')

    const link = screen.getByRole('link', { name: 'Contribuez au simulateur' })
    expect(link).toHaveAttribute('href', '/contribute')
    expect(link).not.toHaveAttribute('target')
    expect(link).not.toHaveAttribute('rel')
  })
})
