import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { toast } from '@/stores/notificationStore'
import Settings from '../Settings'

const { changePassword, regenerateSecret } = vi.hoisted(() => ({ changePassword: vi.fn(), regenerateSecret: vi.fn() }))

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: '1', email: 'test@example.com' }, logout: vi.fn() }),
}))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/components/AnalysisPeriodSettings', () => ({ default: () => null }))
vi.mock('@/api/auth', () => ({
  authApi: {
    changePassword,
    regenerateSecret,
    getCredentials: vi.fn().mockResolvedValue({ success: false }),
    getUsageStats: vi.fn().mockResolvedValue({ success: false }),
  },
}))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const ancienMotDePasse = 'Ancien123!'
const messageTropLong = 'Le mot de passe dépasse la limite de 72 octets (un caractère accentué en compte 2). Choisissez un mot de passe plus court.'

function afficherParametres() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><Settings /></MemoryRouter>
    </QueryClientProvider>,
  )
}

async function soumettreChangement(nouveauMotDePasse = 'Nouveau123!') {
  afficherParametres()
  const [ancien, nouveau, confirmation] = screen.getAllByPlaceholderText('••••••••')
  fireEvent.change(ancien, { target: { value: ancienMotDePasse } })
  fireEvent.change(nouveau, { target: { value: nouveauMotDePasse } })
  fireEvent.change(confirmation, { target: { value: nouveauMotDePasse } })
  fireEvent.click(screen.getByRole('button', { name: 'Modifier le mot de passe' }))
  await waitFor(() => expect(changePassword).toHaveBeenCalledWith(ancienMotDePasse, nouveauMotDePasse))
  return { ancien, nouveau, confirmation }
}

describe('Changement de mot de passe', () => {
  beforeEach(() => vi.clearAllMocks())

  it('affiche le refus de longueur et conserve la saisie', async () => {
    changePassword.mockResolvedValueOnce({ success: false, error: { code: 'PASSWORD_TOO_LONG', message: messageTropLong } })
    const motDePasse = 'é'.repeat(37)
    const { ancien, nouveau, confirmation } = await soumettreChangement(motDePasse)

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith(messageTropLong)
    expect(toast.success).not.toHaveBeenCalled()
    expect(ancien).toHaveValue(ancienMotDePasse)
    expect(nouveau).toHaveValue(motDePasse)
    expect(confirmation).toHaveValue(motDePasse)
  })

  it('signale en français un ancien mot de passe incorrect, d’après le code', async () => {
    changePassword.mockResolvedValueOnce({
      success: false,
      // Le texte de l'API peut changer : seul le code décide
      error: { code: 'INVALID_PASSWORD', message: 'Any server wording' },
    })
    await soumettreChangement()

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith('Le mot de passe actuel est incorrect')
  })

  it('affiche un message par défaut pour un refus sans détail', async () => {
    changePassword.mockResolvedValueOnce({ success: false })
    await soumettreChangement()

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith('Erreur lors du changement de mot de passe')
  })

  it('confirme le succès et vide les trois champs', async () => {
    changePassword.mockResolvedValueOnce({ success: true })
    const { ancien, nouveau, confirmation } = await soumettreChangement()

    await waitFor(() => {
      expect(toast.success).toHaveBeenCalled()
      expect(ancien).toHaveValue('')
      expect(nouveau).toHaveValue('')
      expect(confirmation).toHaveValue('')
    })
    expect(toast.error).not.toHaveBeenCalled()
  })
})

describe('Régénération du client_secret', () => {
  beforeEach(() => vi.clearAllMocks())

  it('n’affiche pas le texte anglais d’axios quand la requête échoue', async () => {
    regenerateSecret.mockRejectedValueOnce(new Error('Request failed with status code 500'))
    afficherParametres()
    fireEvent.click(screen.getByRole('button', { name: /Régénérer le client_secret/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirmer la régénération' }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error).toHaveBeenCalledWith('Erreur lors de la régénération du secret')
  })
})
