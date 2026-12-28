import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { authApi } from '@/api/auth'
import ResetPassword from '../ResetPassword'

vi.mock('@/api/auth', () => ({ authApi: { resetPassword: vi.fn() } }))

it('affiche le refus de longueur sans confirmer la réinitialisation', async () => {
  const message = 'Le mot de passe dépasse la limite de 72 octets (un caractère accentué en compte 2). Choisissez un mot de passe plus court.'
  vi.mocked(authApi.resetPassword).mockResolvedValueOnce({
    success: false,
    error: { code: 'PASSWORD_TOO_LONG', message },
    timestamp: '2026-01-01T00:00:00Z',
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/reset-password?token=jeton-test']}>
        <ResetPassword />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const password = 'é'.repeat(37)
  fireEvent.change(screen.getByLabelText('Nouveau mot de passe'), { target: { value: password } })
  fireEvent.change(screen.getByLabelText('Confirmer le mot de passe'), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: 'Réinitialiser le mot de passe' }))

  expect(await screen.findByText(message)).toBeVisible()
  expect(authApi.resetPassword).toHaveBeenCalledWith('jeton-test', password)
  expect(screen.queryByRole('heading', { name: 'Mot de passe réinitialisé !' })).not.toBeInTheDocument()
})
