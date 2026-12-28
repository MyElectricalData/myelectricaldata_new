import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { authApi } from '@/api/auth'
import Signup from '../Signup'

vi.mock('@/api/auth', () => ({
  authApi: {
    getMe: vi.fn().mockResolvedValue({ success: false }),
    signup: vi.fn(),
  },
}))

afterEach(() => vi.unstubAllEnvs())

it("affiche le refus de longueur du serveur à l'inscription", async () => {
  vi.stubEnv('VITE_SERVER_MODE', 'true')
  vi.stubEnv('VITE_TURNSTILE_SITE_KEY', '')
  const message = 'Le mot de passe dépasse la limite de 72 octets (un caractère accentué en compte 2). Choisissez un mot de passe plus court.'
  vi.mocked(authApi.signup).mockResolvedValueOnce({
    success: false,
    error: { code: 'PASSWORD_TOO_LONG', message },
    timestamp: '2026-01-01T00:00:00Z',
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter><Signup /></MemoryRouter>
    </QueryClientProvider>,
  )
  const email = 'alice@example.com'
  // 73 octets, avec majuscule, minuscule et chiffre : sinon l'API répond 422 avant ce refus
  const password = 'Aa1' + 'é'.repeat(35)
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: email } })
  fireEvent.change(screen.getByLabelText('Mot de passe'), { target: { value: password } })
  fireEvent.change(screen.getByLabelText('Confirmer le mot de passe'), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: 'Créer mon compte' }))

  expect(await screen.findByText(message)).toBeVisible()
  expect(authApi.signup).toHaveBeenCalledWith(expect.objectContaining({ email, password }))
  expect(screen.queryByText('Le mot de passe doit contenir au moins 8 caractères.')).not.toBeInTheDocument()
})
