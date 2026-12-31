import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// Vite ne doit résoudre ces deux modules qu’au moment du test.
const composant = '@/components/AnnouncementBanner'
const api = '@/api/announcements'
const get = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => ({ apiClient: { get } }))

const message = { id: 17, title: 'Maintenance', body: 'Demain matin', severity: 'info', link: null, revision: 1 }
const reponse = (...announcements: unknown[]) => ({ success: true, data: { announcements } })
const fermer = { name: 'Fermer le message' }

beforeEach(() => {
  localStorage.clear()
  get.mockReset()
})

async function afficher() {
  const { default: AnnouncementBanner } = await import(/* @vite-ignore */ composant)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const vue = render(
    <QueryClientProvider client={client}>
      <AnnouncementBanner />
    </QueryClientProvider>
  )
  await waitFor(() => {
    expect(get).toHaveBeenCalledWith('announcements')
    expect(client.getQueryState(['announcements'])?.fetchStatus).toBe('idle')
  })
  return { ...vue, client }
}

it('announcementsApi.list utilise le chemin relatif et conserve la réponse', async () => {
  const { announcementsApi } = await import(/* @vite-ignore */ api)
  const resultat = reponse(message)
  get.mockResolvedValue(resultat)
  expect(await announcementsApi.list()).toEqual(resultat)
  expect(get.mock.calls).toEqual([['announcements']])
})

describe('Bandeau des annonces', () => {
  it('affiche le titre et le corps en texte brut et sécurise le lien HTTPS', async () => {
    const title = '<b>Important</b>'
    const body = '<img src="x" onerror="alert(1)">'
    const link = 'https://example.test/aide'
    get.mockResolvedValue(reponse({ ...message, title, body, link }))
    await afficher()
    const bloc = await screen.findByTestId('announcement')
    expect(bloc).toHaveAttribute('data-severity', 'info')
    expect(bloc).toHaveTextContent(title)
    expect(bloc).toHaveTextContent(body)
    expect(bloc.querySelector('img, b')).toBeNull()
    const lien = within(bloc).getByRole('link', { name: 'En savoir plus' })
    expect(lien).toHaveAttribute('href', link)
    expect(lien).toHaveAttribute('target', '_blank')
    expect(lien.getAttribute('rel')?.split(/\s+/)).toEqual(expect.arrayContaining(['noopener', 'noreferrer']))
  })

  it.each([null, '', 'http://example.test', 'javascript:alert(1)', '//example.test'])(
    'omet le lien %s et garde le message',
    async (link) => {
      get.mockResolvedValue(reponse({ ...message, link }))
      await afficher()
      const bloc = await screen.findByTestId('announcement')
      expect(bloc).toHaveTextContent(message.title)
      expect(bloc.querySelector('a')).toBeNull()
    }
  )

  it.each([
    ['info', 'info'], ['warning', 'warning'], ['future', 'info'], ['end_of_support', 'end_of_support'],
  ])('rend la gravité %s et les commandes autorisées', async (severity, affichage) => {
    get.mockResolvedValue(reponse({ ...message, severity }))
    await afficher()
    const bloc = await screen.findByTestId('announcement')
    expect(bloc).toHaveAttribute('data-severity', affichage)
    if (severity === 'end_of_support') {
      expect(within(bloc).queryByRole('button')).not.toBeInTheDocument()
    } else {
      expect(within(bloc).getByRole('button', fermer)).toHaveAttribute('aria-label', fermer.name)
    }
  })

  it('ferme uniquement le message choisi et le réaffiche à la révision suivante', async () => {
    const user = userEvent.setup()
    const autre = { ...message, id: 18, title: 'Fin de support', severity: 'end_of_support' }
    get.mockResolvedValue(reponse(message, autre))
    const premiere = await afficher()
    expect(await screen.findAllByTestId('announcement')).toHaveLength(2)
    await user.click(screen.getByRole('button', fermer))
    expect(screen.queryByText(message.title)).not.toBeInTheDocument()
    expect(screen.getByTestId('announcement')).toHaveTextContent(autre.title)
    expect(localStorage.length).toBeGreaterThan(0)
    premiere.unmount()

    const suivante = await afficher()
    expect(await screen.findByTestId('announcement')).toHaveTextContent(autre.title)
    expect(screen.queryByText(message.title)).not.toBeInTheDocument()
    suivante.unmount()

    get.mockResolvedValue(reponse({ ...message, revision: 2 }, autre))
    await afficher()
    expect(await screen.findAllByTestId('announcement')).toHaveLength(2)
    expect(screen.getByText(message.title)).toBeVisible()
  })

  it('ramène un avertissement fermé après sept jours dans un onglet resté ouvert', async () => {
    const user = userEvent.setup()
    const depart = Date.now()
    const horloge = vi.spyOn(Date, 'now').mockReturnValue(depart)
    get.mockResolvedValue(reponse({ ...message, severity: 'warning' }))
    const { client } = await afficher()
    await user.click(await screen.findByRole('button', fermer))
    expect(screen.queryByTestId('announcement')).not.toBeInTheDocument()

    // La liste relue est identique : seul le temps a passé
    horloge.mockReturnValue(depart + 7 * 24 * 60 * 60 * 1000)
    await act(() => client.refetchQueries({ queryKey: ['announcements'] }))
    expect(await screen.findByTestId('announcement')).toHaveTextContent(message.title)
    horloge.mockRestore()
  })

  it.each(['vide', 'erreur', 'échec'])('ne rend rien si la réponse est en état %s', async (cas) => {
    if (cas === 'erreur') get.mockRejectedValue(new Error('Hors ligne'))
    else if (cas === 'échec') get.mockResolvedValue({ success: false })
    else get.mockResolvedValue(reponse())
    const { container } = await afficher()
    expect(container).toBeEmptyDOMElement()
  })
})
