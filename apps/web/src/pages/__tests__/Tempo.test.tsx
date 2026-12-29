import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Tempo from '../Tempo'

vi.mock('../../hooks/useAppMode', () => ({ useAppMode: () => ({ isClientMode: false }) }))
vi.mock('../../hooks/usePermissions', () => ({ usePermissions: () => ({ isAdmin: () => false }) }))
vi.mock('../../api/tempo', () => ({
  tempoApi: {
    getDays: async () => ({
      success: true,
      data: [
        { date: '2027-10-05', color: 'BLUE' },
        { date: '2027-10-06', color: 'BLUE' },
      ],
    }),
    getForecast: async () => ({ success: false }),
    getForecastAccuracy: async () => ({ success: false }),
  },
}))

afterEach(() => vi.useRealTimers())

describe('Page Tempo', () => {
  it('décompte les deux jours bleus annoncés sur les 301 de la saison 2027/2028', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2027-10-05T12:00:00Z'))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={client}><Tempo /></QueryClientProvider>)

    const label = await screen.findByText('Jours Bleus Restants')
    const card = label.parentElement!.parentElement!
    expect.soft(label.nextElementSibling).toHaveTextContent(/^299$/)
    expect.soft(card).toHaveTextContent(/\/\s*301\b/)
    expect.soft(screen.getByText(/^Jour Bleu \(/)).toHaveTextContent('Jour Bleu (301 jours/an)')
    const bar = card.querySelector<HTMLElement>('[style*="width"]')
    expect.soft(parseFloat(bar?.style.width ?? '')).toBeCloseTo((2 / 301) * 100, 5)
    expect(bar?.style.width).toMatch(/%$/)
  })
})
