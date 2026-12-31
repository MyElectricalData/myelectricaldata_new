import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

const { api } = vi.hoisted(() => ({
  api: { list: vi.fn(), adminList: vi.fn(), audience: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}))
vi.mock('@/api/announcements', () => ({ announcementsApi: api }))

import Announcements from '@/pages/Admin/Announcements'

const message = {
  id: 7, title: 'Fin de support', body: 'Mettez à jour', severity: 'end_of_support', link: 'https://example.test/maj',
  before_version: '2.70', starts_at: '2026-11-01T10:00:00+00:00', ends_at: null, active: true, revision: 1,
  created_at: '2026-11-01T09:00:00+00:00', updated_at: '2026-11-01T09:00:00+00:00',
}
const contenu = {
  title: message.title, body: message.body, severity: message.severity, link: message.link,
  before_version: message.before_version, ends_at: null,
}

beforeEach(() => {
  vi.resetAllMocks()
  api.adminList.mockResolvedValue({ success: true, data: { announcements: [message] } })
  api.audience.mockImplementation(async (v: string | null) => ({ success: true, data: { accounts: v ? 12 : 1500 } }))
  for (const ecriture of [api.create, api.update, api.remove]) ecriture.mockResolvedValue({ success: true, data: {} })
})

async function ouvrir() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalider = vi.spyOn(client, 'invalidateQueries')
  render(<QueryClientProvider client={client}><Announcements /></QueryClientProvider>)
  return { invalider, ligne: within(await screen.findByTestId('announcement-row-7')) }
}

const saisir = (champ: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(champ), { target: { value } })
const enregistrer = () => fireEvent.submit(screen.getByRole('form', { name: 'Message' }))

describe('Administration des messages', () => {
  it('annonce qui sera visé et montre l’aperçu avant l’enregistrement', async () => {
    await ouvrir()
    const visés = screen.getByTestId('audience')
    await waitFor(() => expect(visés).toHaveTextContent('Tout le monde : 1500 comptes'))
    saisir(/avant la version/, '2.70')
    await waitFor(() => expect(visés).toHaveTextContent('Clients avant la version 2.70 : 12 comptes'))
    saisir('Titre', 'Nouvelle version')
    expect(screen.getByTestId('announcement')).toHaveTextContent('Nouvelle version')
    saisir('Gravité', 'end_of_support')
    expect(screen.queryByRole('button', { name: 'Fermer le message' })).not.toBeInTheDocument()
  })

  it('crée un message inactif par défaut, champs vides à null et dates avec fuseau', async () => {
    const { invalider } = await ouvrir()
    saisir('Titre', ' Maintenance ')
    saisir('Texte', 'Demain')
    saisir(/Début/, '2026-12-31T08:30')
    enregistrer()
    await waitFor(() => expect(api.create).toHaveBeenCalledWith({
      title: 'Maintenance', body: 'Demain', severity: 'info', link: null, before_version: null,
      starts_at: new Date(2026, 11, 31, 8, 30).toISOString(), ends_at: null, active: false,
    }))
    await waitFor(() => expect(screen.getByLabelText('Titre')).toHaveValue(''))
    expect(invalider).toHaveBeenCalledWith({ queryKey: ['announcements'] })
  })

  it('refuse une version illisible et une fin avant le début', async () => {
    await ouvrir()
    saisir('Titre', 'Maintenance')
    saisir('Texte', 'Demain')
    saisir(/avant la version/, '2.70rc1')
    expect(screen.getByText(/Numéro attendu/)).toBeVisible()
    expect(screen.getByTestId('audience')).toHaveTextContent('inconnu')
    enregistrer()
    saisir(/avant la version/, '')
    saisir(/Début/, '2026-12-31T08:30')
    saisir(/Fin \(/, '2026-12-31T08:30')
    expect(screen.getByText('La fin doit être postérieure au début.')).toBeVisible()
    enregistrer()
    expect(api.create).not.toHaveBeenCalled()
    expect(api.audience).not.toHaveBeenCalledWith('2.70rc1')
  })

  it('modifie en renvoyant tous les champs, au même instant de début', async () => {
    const { ligne } = await ouvrir()
    await userEvent.click(ligne.getByRole('button', { name: 'Modifier' }))
    saisir('Texte', 'Version 2.70 requise')
    enregistrer()
    await waitFor(() => expect(api.update).toHaveBeenCalledWith(7, {
      ...contenu, body: 'Version 2.70 requise', starts_at: '2026-11-01T10:00:00.000Z', active: true,
    }))
  })

  it('désactive sans toucher au contenu, et ne réactive pas depuis le formulaire ouvert', async () => {
    const { ligne } = await ouvrir()
    await userEvent.click(ligne.getByRole('button', { name: 'Modifier' }))
    expect(screen.getByLabelText(/^Actif/)).toBeChecked()
    await userEvent.click(ligne.getByRole('button', { name: 'Désactiver' }))
    await waitFor(() => expect(api.update).toHaveBeenCalledWith(7, {
      ...contenu, starts_at: message.starts_at, active: false,
    }))
    await waitFor(() => expect(screen.getByLabelText(/^Actif/)).not.toBeChecked())
  })

  it('demande confirmation avant de supprimer', async () => {
    const { ligne } = await ouvrir()
    await userEvent.click(ligne.getByRole('button', { name: /^Supprimer/ }))
    expect(api.remove).not.toHaveBeenCalled()
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith(7))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('garde la saisie si l’enregistrement échoue', async () => {
    api.create.mockRejectedValue({ response: { data: { detail: [{ msg: 'refus' }] } } })
    await ouvrir()
    saisir('Titre', 'Maintenance')
    saisir('Texte', 'Demain')
    enregistrer()
    await waitFor(() => expect(api.create).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeEnabled())
    expect(screen.getByLabelText('Titre')).toHaveValue('Maintenance')
  })
})
