import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
const { adminApi, toast } = vi.hoisted(() => ({ adminApi: { getGlobalStats: vi.fn(), clearAllCache: vi.fn(), getClientVersionsHistory: vi.fn() }, toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
import Dashboard from '@/pages/Admin/Dashboard'
import Stats from '@/pages/Admin/Stats'
function afficher(families: unknown[], page = <Stats />) {
  adminApi.getGlobalStats.mockResolvedValue({ success: true, data: { total_users: 3, active_users: 3, total_pdls: 0, today_api_calls: { total: 0, cached: 0, no_cache: 0 }, endpoint_stats: {}, top_users: [], date: '2026-12-16', client_versions: { latest: '2.50.0', families } } })
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={query}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>
  render(page, { wrapper })
}
it('affiche les familles, comptes, versions et statut', async () => {
  afficher([{ family: 'MyElectricalData-Client', users: 3, versions: [{ version: '2.49.2', users: 2, up_to_date: false, ambiguous: false, comparable: true }] }])
  expect(await screen.findByText('Versions des clients')).toBeTruthy()
  const nom = screen.getByText('MyElectricalData-Client', { selector: 'span' })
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
  expect(await screen.findByText('HomeAssistant', { selector: 'span' })).toBeTruthy()
  expect(screen.queryByLabelText(/obsolète/i)).toBeNull()
  expect(screen.getByLabelText(/Non comparable/i)).toBeTruthy()
})
it('affiche un état vide', async () => {
  afficher([])
  expect(await screen.findByText('Versions des clients')).toBeTruthy()
  expect(screen.getByText('Aucun client détecté')).toBeTruthy()
})
it('garde l\'ordre des versions rendu par l\'API', async () => {
  const v = (version: string, users: number) => ({ version, users, up_to_date: false, ambiguous: false, comparable: true })
  afficher([{ family: 'MyElectricalData-Client', users: 9, versions: [v('2.50.1', 1), v('2.50.0', 3), v('2.9.0', 5)] }])
  const carte = (await screen.findByText('MyElectricalData-Client', { selector: 'span' })).closest('.card') as HTMLElement
  expect(within(carte).getAllByRole('listitem').map((li) => li.querySelector('.font-mono')?.textContent)).toEqual(['2.50.1', '2.50.0', '2.9.0'])
})
it('signale une erreur de chargement', async () => {
  adminApi.getGlobalStats.mockRejectedValue(new Error('500'))
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={query}><MemoryRouter><Stats /></MemoryRouter></QueryClientProvider>)
  expect(await screen.findByText('Erreur de chargement')).toBeTruthy()
})
it('le tableau de bord ne porte plus l\'encart', async () => {
  afficher([{ family: 'HomeAssistant', users: 1, versions: [] }], <Dashboard />)
  expect(await screen.findByText('2026-12-16')).toBeTruthy() // statistiques chargées
  expect(screen.queryByText('Versions des clients')).toBeNull()
})
it('filtre les clients vus depuis N jours (paramètre client_days)', async () => {
  afficher([{ family: 'HomeAssistant', users: 1, versions: [] }])
  await screen.findByText('HomeAssistant', { selector: 'span' })
  expect(adminApi.getGlobalStats).toHaveBeenLastCalledWith(undefined)
  fireEvent.change(screen.getByLabelText('Clients vus'), { target: { value: '7' } })
  await waitFor(() => expect(adminApi.getGlobalStats).toHaveBeenLastCalledWith({ client_days: 7 }))
})
