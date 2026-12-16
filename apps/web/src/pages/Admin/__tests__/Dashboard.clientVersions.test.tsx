import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
const { adminApi, toast } = vi.hoisted(() => ({ adminApi: { getGlobalStats: vi.fn(), clearAllCache: vi.fn() }, toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
import Dashboard from '@/pages/Admin/Dashboard'
function afficher(families: unknown[]) {
  adminApi.getGlobalStats.mockResolvedValue({ success: true, data: { total_users: 3, active_users: 3, total_pdls: 0, today_api_calls: { total: 0, cached: 0, no_cache: 0 }, endpoint_stats: {}, top_users: [], date: '2026-12-16', client_versions: { latest: '2.50.0', families } } })
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={query}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>
  render(<Dashboard />, { wrapper })
}
it('affiche les familles, comptes, versions et statut', async () => {
  afficher([{ family: 'MyElectricalData-Client', users: 3, versions: [{ version: '2.49.2', users: 2, up_to_date: false, ambiguous: false, comparable: true }] }])
  expect(await screen.findByText('Versions des clients')).toBeTruthy()
  const nom = screen.getByText('MyElectricalData-Client')
  expect(nom).toBeTruthy()
  expect(screen.getByText('2.49.2')).toBeTruthy()
  expect(screen.queryByText(/obsolète/i) || screen.queryByTitle(/obsolète/i) || screen.queryByLabelText(/obsolète/i)).toBeTruthy()
  const carte = nom.closest('.card') as HTMLElement
  expect(within(carte).getByText('3 utilisateurs')).toBeTruthy()
  // le compteur de la version est un vrai texte (pas du contenu CSS), lu dans la ligne de sa version
  const ligne = screen.getByText('2.49.2').closest('li') as HTMLElement
  expect(within(ligne).getByText('2', { exact: true })).toBeTruthy()
})
it('ne dit pas obsolète une famille non comparable à la passerelle', async () => {
  afficher([{ family: 'HomeAssistant', users: 1, versions: [{ version: '2024.12.1', users: 1, up_to_date: false, ambiguous: false, comparable: false }] }])
  expect(await screen.findByText('HomeAssistant')).toBeTruthy()
  expect(screen.queryByLabelText(/obsolète/i)).toBeNull()
  expect(screen.getByLabelText(/Non comparable/i)).toBeTruthy()
})
it('affiche un état vide', async () => {
  afficher([])
  expect(await screen.findByText('Versions des clients')).toBeTruthy()
  expect(screen.getByText('Aucun client détecté')).toBeTruthy()
})
