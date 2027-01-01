import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AxiosError, AxiosHeaders } from 'axios'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'

import Users from '@/pages/Admin/Users'
import { useNotificationStore } from '@/stores/notificationStore'

const { adminApi, rolesApi } = vi.hoisted(() => ({
  adminApi: {
    listUsers: vi.fn(),
    getUserStats: vi.fn(),
    createUser: vi.fn(),
    resetUserPassword: vi.fn(),
  },
  rolesApi: { getRoles: vi.fn() },
}))
vi.mock('@/api/admin', () => ({ adminApi }))
vi.mock('@/api/roles', () => ({ rolesApi }))
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: 'admin', is_admin: true } }) }))

const adresse = 'bruyere@floraison.test'
const compte = {
  id: 'cible',
  email: 'saxifrage@myosotis.test',
  client_id: 'client',
  created_at: '2026-01-01T00:00:00Z',
  is_active: true,
  email_verified: true,
  pdl_count: 0,
  role: { name: 'visitor', display_name: 'Visiteur' },
  usage_stats: { cached_requests: 0, cached_limit: 10, no_cache_requests: 0, no_cache_limit: 10 },
  clients: [],
}
const envoyé = { success: true, data: { user_id: compte.id, email_sent: true } }
const nonEnvoyé = { success: true, data: { user_id: compte.id, email_sent: false } }
const lienEnvoyé = /lien.*(?:envoyé|transmis|expédié)|(?:envoyé|transmis|expédié).*lien/i

beforeEach(async () => {
  vi.resetAllMocks()
  useNotificationStore.getState().clearAll()
  adminApi.listUsers.mockResolvedValue({ success: true, data: { users: [compte] } })
  adminApi.getUserStats.mockResolvedValue({ success: true, data: {} })
  rolesApi.getRoles.mockResolvedValue({ success: true, data: [] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><Users /></MemoryRouter>
    </QueryClientProvider>
  )
  await screen.findByText(compte.email)
})

async function notifications() {
  const lire = () => useNotificationStore.getState().toasts
  await waitFor(() => expect(lire().length).toBeGreaterThan(0))
  return lire()
}

async function vérifierEnvoi() {
  const messages = await notifications()
  const succès = messages.filter(t => t.type === 'success').map(t => t.message)
  expect(succès).toContainEqual(expect.stringMatching(lienEnvoyé))
}

async function sansSuccès() {
  const messages = await notifications()
  expect.soft(messages.filter(t => t.type === 'success')).toEqual([])
  return messages.map(t => t.message).join(' ')
}

function créer(saisie = adresse) {
  fireEvent.click(screen.getByRole('button', { name: /créer un utilisateur/i }))
  const champ = screen.getByPlaceholderText(/utilisateur@/i)
  fireEvent.change(champ, { target: { value: saisie } })
  fireEvent.click(screen.getByRole('button', { name: /^créer$/i }))
}

it('annonce le lien envoyé et ferme la fenêtre de création', async () => {
  adminApi.createUser.mockResolvedValue(envoyé)
  créer()
  await vérifierEnvoi()
  expect(screen.queryByRole('heading', { name: /créer un utilisateur/i })).toBeNull()
  expect(screen.queryByDisplayValue(adresse)).toBeNull()
})

it('signale le doublon en français et garde la saisie dans la fenêtre ouverte', async () => {
  adminApi.createUser.mockResolvedValue({
    success: false, error: { code: 'USER_EXISTS', message: 'User already exists' },
  })
  créer()
  const message = await sansSuccès()
  expect.soft(message).toMatch(/(?:adresse|mail|courriel).*(?:déjà|existe|utilisée|prise)/i)
  expect.soft(screen.queryByRole('heading', { name: /créer un utilisateur/i })).not.toBeNull()
  expect(screen.queryByDisplayValue(adresse)).not.toBeNull()
})

it('distingue la création réussie de l’échec du mail', async () => {
  adminApi.createUser.mockResolvedValue(nonEnvoyé)
  créer()
  const message = await sansSuccès()
  expect(message).toMatch(/(?:compte|utilisateur).*créé|création.*réussi/i)
  expect(message).toMatch(/mail|courriel|lien|envoi/i)
  expect(message).toMatch(/pas |non |échec|échoué|impossible|aucun|erreur|sans |indisponible/i)
  expect(message).not.toMatch(/(?:lien|mail|courriel) (?:a été |bien )envoyé|envoyé avec succès/i)
})

it('explique en français le rejet HTTP 422 de l’adresse', async () => {
  const erreur = new AxiosError('Request failed with status code 422', 'ERR_BAD_REQUEST')
  erreur.response = {
    status: 422,
    statusText: 'Unprocessable Entity',
    headers: {},
    config: { headers: new AxiosHeaders() },
    data: { detail: [{ loc: ['body', 'email'], type: 'value_error', msg: 'value is not a valid email address' }] },
  }
  adminApi.createUser.mockRejectedValue(erreur)
  créer('bruyere@floraison')
  const message = await sansSuccès()
  expect(message).toMatch(/adresse|mail|courriel/i)
  expect(message).toMatch(/invalide|incorrect|non valide|pas valide|pas (?:une )?.*valide|format.*erroné/i)
})

function confirmation() {
  fireEvent.click(screen.getByTitle(/réinitialiser le mot de passe/i))
  const annuler = screen.getByRole('button', { name: /annuler/i })
  return annuler.closest<HTMLElement>('[role="dialog"]') ?? annuler.parentElement!.parentElement!
}

function réinitialiser() {
  const fenêtre = confirmation()
  fireEvent.click(within(fenêtre).getByRole('button', { name: /réinitialiser|envoyer|confirmer/i }))
}

it('précise la durée du lien, le renvoi possible et le maintien du mot de passe actuel', () => {
  const texte = confirmation().textContent?.replace(/\s+/g, ' ')
  expect.soft(texte).toMatch(/lien.*(?:expir|valab|valid|durée|pendant).*(?:\b1|une)\s*h/i)
  expect.soft(texte).toMatch(/renvo|réenvo|réexpédi|nouvel envoi|(?:nouveau|autre) lien|envoy.*à nouveau/i)
  expect(texte).toMatch(/mot de passe.*(?:reste|demeure|toujours|inchangé|ne chang|continue|conserv|sera val)/i)
})

it('annonce l’envoi du lien après confirmation', async () => {
  adminApi.resetUserPassword.mockResolvedValue(envoyé)
  réinitialiser()
  await vérifierEnvoi()
  expect(adminApi.resetUserPassword).toHaveBeenCalledWith(compte.id)
})

it.each([
  ['mail non envoyé', nonEnvoyé],
  ['utilisateur inconnu', { success: false, error: { code: 'USER_NOT_FOUND', message: 'User not found' } }],
] as const)('signale l’échec du bouton sans succès pour %s', async (_, réponse) => {
  adminApi.resetUserPassword.mockResolvedValue(réponse)
  réinitialiser()
  const message = await sansSuccès()
  const échec = /pas |non |échec|échoué|impossible|erreur|introuvable|inconnu|indisponible|not found|refus|aucun/i
  expect(message).toMatch(échec)
})
