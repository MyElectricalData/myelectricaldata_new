import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { AxiosError, AxiosHeaders } from 'axios'
import { pdlApi } from '@/api/pdl'
import { ContractServer, renderCard } from '@/test/pdlContractServer'
import type { PDL } from '@/types/api'

const { toast } = vi.hoisted(() => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }))
vi.mock('@/api/pdl', () => ({ pdlApi: { updateContract: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/api/sync', () => ({ syncApi: {} }))
vi.mock('@/api/oauth', () => ({ oauthApi: {} }))
vi.mock('../OfferSelector', () => ({ default: () => null }))
vi.mock('../CustomOfferForm', () => ({ default: () => null }))
vi.mock('@/api/energyQueries', () => ({
  offersWithHistoryQueryOptions: () => ({
    queryKey: ['offres-fictives'],
    queryFn: async () => ['ZEN_FLEX', 'TEMPO'].map(id => ({ id, offer_type: id, name: 'Offre fictive' })),
  }),
}))

const champs = [
  { cle: 'subscribed_power', bloc: 'contract-source-power', valeur: 9, texte: '9 kVA' },
  { cle: 'offpeak_hours', bloc: 'contract-source-offpeak', valeur: ['23:54-08:54'], texte: '23h54-8h54' },
] as const

type Origine = 'manual' | 'enedis' | 'account'
type Options = {
  origine?: Origine
  differe?: boolean
  reforme?: boolean
  partage?: boolean
  client?: boolean
  offre?: string
  vide?: boolean
}

async function afficher({ origine = 'enedis', differe = true, reforme = false, partage, client = true, offre, vide }: Options = {}) {
  const serveur = new ContractServer({
    shared_owner_email: partage ? 'titulaire@example.invalid' : undefined,
    selected_offer_id: offre,
  })
  serveur.power = origine === 'enedis' && !differe ? 9 : 6
  if (origine === 'enedis' && !differe) serveur.hours = { ranges: ['23:54-08:54'] }
  const instantane = serveur.snapshot
  serveur.snapshot = () => ({
    ...instantane(),
    ...(vide && { subscribed_power: undefined, offpeak_hours: undefined }),
    contract_sources: Object.fromEntries(champs.map(champ => [champ.cle, {
      source: origine, since: origine === 'manual' ? '2026-12-29' : null,
      enedis: origine === 'account' ? null : champ.valeur, enedis_changed: reforme, differs: differe,
    }])) as unknown as PDL['contract_sources'],
  })
  vi.mocked(pdlApi.updateContract).mockImplementation(serveur.update)
  renderCard(serveur, client)
  await screen.findAllByText('00000000000001')
  return serveur
}

beforeEach(() => vi.clearAllMocks())

it.each(champs)('affiche la date, la référence et le retour à Enedis pour $cle', async champ => {
  await afficher({ origine: 'manual' })
  const bloc = screen.getByTestId(champ.bloc)
  expect(bloc).toHaveTextContent('Votre saisie du 29/12/2026')
  expect(bloc).toHaveTextContent(`Enedis indique ${champ.texte}`)
  expect(bloc).not.toHaveTextContent('Enedis a changé')
  fireEvent.click(within(bloc).getByRole('button', { name: 'Revenir à Enedis' }))
  await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledWith('pdl-test', { [champ.cle]: champ.valeur }))
})

it.each(champs)('ne propose rien quand Enedis rejoint la saisie pour $cle', async champ => {
  await afficher({ origine: 'manual', differe: false })
  const bloc = screen.getByTestId(champ.bloc)
  expect(bloc).toHaveTextContent('Votre saisie du 29/12/2026')
  expect(bloc).not.toHaveTextContent('Enedis indique')
  expect(within(bloc).queryAllByRole('button')).toHaveLength(0)
})

it.each(champs)('signale la réforme et propose le retour pour $cle', async champ => {
  await afficher({ origine: 'manual', reforme: true })
  const bloc = screen.getByTestId(champ.bloc)
  expect(bloc).toHaveTextContent('Votre saisie du 29/12/2026')
  expect(bloc).toHaveTextContent('Enedis a changé depuis votre saisie')
  expect(bloc).toHaveTextContent(champ.texte)
  expect(within(bloc).getByRole('button', { name: 'Revenir à Enedis' })).toBeVisible()
})

it.each(champs.flatMap(champ => ['garder', 'prendre'].map(geste => ({ ...champ, geste }))))(
  'permet de $geste la valeur pour $cle', async champ => {
    await afficher()
    const bloc = screen.getByTestId(champ.bloc)
    expect(bloc).toHaveTextContent(`Les exports utilisent la valeur Enedis : ${champ.texte}`)
    const garder = champ.geste === 'garder'
    fireEvent.click(within(bloc).getByRole('button', {
      name: garder ? 'Garder ma valeur partout' : /Prendre celle d['’]Enedis/,
    }))
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledWith('pdl-test',
      garder ? { keep: [champ.cle] } : { [champ.cle]: champ.valeur }))
  },
)

it.each(champs)('annonce la valeur suivie par les exports quand la carte n\'en a pas pour $cle', async champ => {
  await afficher({ vide: true })
  const bloc = screen.getByTestId(champ.bloc)
  expect(bloc).toHaveTextContent(`Les exports utilisent la valeur Enedis : ${champ.texte}`)
  expect(within(bloc).getAllByRole('button').map(bouton => bouton.textContent)).toEqual(["Prendre celle d'Enedis"])
})

it.each(['manual', 'enedis'] as const)('informe le lecteur du partage sans bouton pour la source %s', async origine => {
  await afficher({ origine, partage: true })
  for (const champ of champs) {
    const bloc = screen.getByTestId(champ.bloc)
    expect(bloc).toHaveTextContent(champ.texte)
    expect(within(bloc).queryAllByRole('button')).toHaveLength(0)
  }
})

it.each([
  ['valeurs identiques', { differe: false }],
  ['référence inconnue', { origine: 'account', differe: false }],
  ['mode serveur', { client: false }],
] as const)('omet les deux mentions pour %s', async (_, options) => {
  await afficher(options)
  for (const champ of champs) expect(screen.queryByTestId(champ.bloc)).not.toBeInTheDocument()
})

it.each(['ZEN_FLEX', 'TEMPO'])('réserve la mention à la puissance avec la grille %s', async offre => {
  await afficher({ offre })
  expect(screen.getByTestId('contract-source-power')).toBeVisible()
  await waitFor(() => expect(screen.queryByTestId('contract-source-offpeak')).not.toBeInTheDocument())
})

it('affiche le motif du refus de garder la puissance', async () => {
  await afficher()
  const detail = 'Modification refusée pour ce contrat fictif'
  const config = { headers: new AxiosHeaders() }
  vi.mocked(pdlApi.updateContract).mockRejectedValueOnce(new AxiosError('HTTP 403', undefined, config, undefined, {
    status: 403, statusText: '', data: { detail }, headers: {}, config,
  }))
  fireEvent.click(within(screen.getByTestId('contract-source-power')).getByRole('button', { name: 'Garder ma valeur partout' }))
  await waitFor(() => expect(
    toast.error.mock.calls.some(([texte]) => String(texte).includes(detail)) ||
      screen.queryAllByText(detail, { exact: false }).some(element => element.checkVisibility?.() ?? true),
  ).toBe(true))
})
