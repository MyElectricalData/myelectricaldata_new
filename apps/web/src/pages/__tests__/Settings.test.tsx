import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import Settings from '../Settings'

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: '1', email: 'test@example.com' }, logout: vi.fn() }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/api/auth', () => ({ authApi: { getCredentials: vi.fn().mockResolvedValue({ success: false }), getUsageStats: vi.fn().mockResolvedValue({ success: false }) } }))
vi.mock('@/components/AnalysisPeriodSettings', () => ({ default: () => <div>Réglages de période d’analyse</div> }))

describe('Mon compte', () => {
  it('conserve la carte Thème et ses trois choix', () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={client}><MemoryRouter><Settings /></MemoryRouter></QueryClientProvider>)
    expect(screen.getByRole('heading', { name: 'Thème', level: 2 })).toBeInTheDocument()
    for (const nom of ['Clair', 'Sombre', 'Système']) {
      expect(screen.getByRole('button', { name: new RegExp(nom) })).toBeInTheDocument()
    }
  })
})
