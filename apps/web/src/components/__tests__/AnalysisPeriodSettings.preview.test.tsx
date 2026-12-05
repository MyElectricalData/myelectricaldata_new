import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { dailyHistory } from '@/test/history'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import AnalysisPeriodSettings from '../AnalysisPeriodSettings'

vi.mock('@/api/auth', () => ({ authApi: { getAnalysisPeriod: vi.fn(() => Promise.resolve({ success: true, data: { analysis_period: null } })), saveAnalysisPeriod: vi.fn() } }))
vi.mock('@/hooks/useAppMode', () => ({ useAppMode: () => ({ mode: 'client', isClientMode: true, isServerMode: false }) }))
const original = useDatePreferencesStore.getState()
const originalPdl = usePdlStore.getState().selectedPdl
beforeEach(() => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date(2026, 11, 4, 12)); usePdlStore.setState({ selectedPdl: 'pdl' }); useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } }) })
afterEach(() => { vi.useRealTimers(); usePdlStore.setState({ selectedPdl: originalPdl }); useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }) })
function show(available: boolean) {
  const client = new QueryClient()
  if (available) client.setQueryData(['consumptionDaily', 'pdl'], { success: true, data: dailyHistory('CONS', 1000, '2026-01-01', '2026-09-20') })
  render(<QueryClientProvider client={client}><AnalysisPeriodSettings /></QueryClientProvider>)
}
describe('Aperçu de la période d’analyse', () => {
  it('utilise la dernière date de consommation disponible pour le PDL', () => {
    show(true)
    expect(screen.getByText('13 octobre 2025')).toBeInTheDocument()
    expect(screen.getByText('20 septembre 2026')).toBeInTheDocument()
  })
  it('sans date disponible, utilise hier', () => {
    show(false)
    expect(screen.getByText('13 octobre 2026')).toBeInTheDocument()
    expect(screen.getByText('3 décembre 2026')).toBeInTheDocument()
  })
  it('suit le cache : la consommation arrivée après le rendu met l’aperçu à jour', async () => {
    const client = new QueryClient()
    render(<QueryClientProvider client={client}><AnalysisPeriodSettings /></QueryClientProvider>)
    expect(screen.getByText('3 décembre 2026')).toBeInTheDocument()

    act(() => {
      client.setQueryData(['consumptionDaily', 'pdl'], { success: true, data: dailyHistory('CONS', 1000, '2026-01-01', '2026-09-20') })
    })

    // Notification du cache différée par react-query (notifyManager) : attente du nouveau rendu
    expect(await screen.findByText('13 octobre 2025')).toBeInTheDocument()
    expect(screen.getByText('20 septembre 2026')).toBeInTheDocument()
  })
  it('année glissante : même début que les pages (lendemain de la date un an avant)', () => {
    useDatePreferencesStore.setState({ preset: 'rolling' })
    show(true)
    expect(screen.getByText('21 septembre 2025')).toBeInTheDocument()
    expect(screen.getByText('20 septembre 2026')).toBeInTheDocument()
  })
})
