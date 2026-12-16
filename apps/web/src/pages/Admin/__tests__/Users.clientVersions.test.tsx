import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'

const { adminApi, rolesApi, toast } = vi.hoisted(() => ({
  adminApi: { listUsers: vi.fn(), getGlobalStats: vi.fn() },
  rolesApi: { getRoles: vi.fn() },
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/api/admin', () => ({ adminApi }))
vi.mock('@/api/roles', () => ({ rolesApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: 'admin', is_admin: true } }) }))
import Users from '@/pages/Admin/Users'

const client = (family: string, version: string, up_to_date: boolean, ambiguous = false) => ({ family, version, up_to_date, ambiguous, comparable: family === 'MyElectricalData-Client', last_seen: '2026-12-16T01:00:00Z' })
const user = (id: string, clients: ReturnType<typeof client>[]) => ({ id, email: `${id}@example.test`, client_id: id, created_at: '2026-01-01T00:00:00Z', is_active: true, email_verified: true, pdl_count: 0, role: { name: 'visitor', display_name: 'Visiteur' }, usage_stats: { cached_requests: 0, cached_limit: 10, no_cache_requests: 0, no_cache_limit: 10 }, clients })
function afficher() {
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={query}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>
  render(<Users />, { wrapper })
}
beforeEach(() => {
  vi.clearAllMocks()
  adminApi.listUsers.mockResolvedValue({ success: true, data: { users: [user('avec', [client('MyElectricalData-Client', '2.49.2', false), client('MyElectricalData-Client', '2.50.0', true), client('HomeAssistant', '2024.12.1', false), client('MyElectricalData-Client', '1.0', false, true)]), user('sans', [])] } })
  adminApi.getGlobalStats.mockResolvedValue({ success: true, data: {} })
  rolesApi.getRoles.mockResolvedValue({ success: true, data: [] })
})
it('affiche les clients, leur statut et l’ambiguïté', async () => {
  afficher()
  await screen.findByText('avec@example.test')
  expect(screen.getByRole('columnheader', { name: /Clients/i })).toBeTruthy()
  const row = screen.getByText('avec@example.test').closest('tr')!
  expect(within(row).getByText(/MyElectricalData-Client\s+2\.49\.2/)).toBeTruthy()
  expect(within(row).getByText(/HomeAssistant\s+2024\.12\.1/)).toBeTruthy()
  expect(row.querySelectorAll('[aria-label="Version obsolète"]')).toHaveLength(1)
  expect(row.querySelectorAll('[aria-label="Version à jour"]')).toHaveLength(1)
  // Home Assistant : son numéro n'est pas celui de la passerelle, jamais « obsolète »
  expect(row.querySelectorAll('[aria-label*="Non comparable"]')).toHaveLength(1)
  // MED-249 : /1.0 = myelectricaldata_new 1.9.0 à 2.0.0 (le client V1 n'envoie pas ce User-Agent)
  expect(within(row).queryByText(/1\.9\.0 à 2\.0\.0/) || row.querySelector('[title*="1.9.0 à 2.0.0"]')).toBeTruthy()
  expect(row.textContent).not.toMatch(/V1/)
})
it('affiche un tiret pour un utilisateur sans client', async () => {
  afficher()
  const row = (await screen.findByText('sans@example.test')).closest('tr')!
  const headers = screen.getAllByRole('columnheader')
  const index = headers.findIndex(h => /Clients/i.test(h.textContent || ''))
  expect(index).toBeGreaterThanOrEqual(0)
  expect(within(row).getAllByRole('cell')[index].textContent?.trim()).toBe('-')
})
// MED-249 : filtre par état du client, mêmes règles que les pastilles (HomeAssistant n'est jamais « obsolète »)
const emails = () => screen.getAllByRole('row').slice(1).map((r) => r.querySelector('td')?.textContent ?? '').map((t) => t.match(/[a-z-]+@example\.test/)?.[0]).filter(Boolean)
it.each([
  ['obsolete', ['vieux@example.test']],
  ['ambiguous', ['indetermine@example.test']],
  ['to_update', ['vieux@example.test', 'indetermine@example.test']],
  ['up_to_date', ['ajour@example.test']],
  ['none', ['sans@example.test']],
  ['all', ['vieux@example.test', 'indetermine@example.test', 'ajour@example.test', 'ha@example.test', 'sans@example.test']],
])('filtre Client = %s', async (valeur, attendus) => {
  adminApi.listUsers.mockResolvedValue({ success: true, data: { users: [
    user('vieux', [client('MyElectricalData-Client', '2.22.0', false)]),
    user('indetermine', [client('MyElectricalData-Client', '1.0', false, true)]),
    user('ajour', [client('MyElectricalData-Client', '2.53.0', true)]),
    user('ha', [client('HomeAssistant', '2026.12.2', false)]),
    user('sans', []),
  ] } })
  afficher()
  await screen.findByText('vieux@example.test')
  fireEvent.change(screen.getByLabelText('Filtrer par client'), { target: { value: valeur } })
  expect(emails().sort()).toEqual([...attendus].sort())
})
