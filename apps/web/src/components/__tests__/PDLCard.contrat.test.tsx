import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, getNodeText, screen, within } from '@testing-library/react'
import { onlineManager } from '@tanstack/react-query'
import { AxiosError, AxiosHeaders } from 'axios'
import { ContractServer, renderCard } from '@/test/pdlContractServer'
import { pdlApi } from '@/api/pdl'

const { toast } = vi.hoisted(() => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }))
vi.mock('@/api/pdl', () => ({ pdlApi: { updateContract: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/api/sync', () => ({ syncApi: {} }))
vi.mock('@/api/oauth', () => ({ oauthApi: {} }))
vi.mock('../OfferSelector', () => ({ default: () => null }))
vi.mock('../CustomOfferForm', () => ({ default: () => null }))
vi.mock('@/api/energyQueries', () => ({
  offersWithHistoryQueryOptions: () => ({
    queryKey: ['energy-offers', 'with-history'],
    queryFn: async () => [
      { id: 'saison', offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex' },
      { id: 'flex', offer_type: 'ZEN_FLEX', name: 'Offre fictive' },
      { id: 'standard', offer_type: 'HC_HP', name: 'Contrat standard' },
    ],
  }),
}))

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms) })
}

async function mount(fields: ConstructorParameters<typeof ContractServer>[0] = {}, clientMode = true) {
  const server = new ContractServer(fields)
  vi.mocked(pdlApi.updateContract).mockImplementation(server.update)
  renderCard(server, clientMode)
  await advance(10)
  await advance(10)
  expect(power()).toHaveValue('9')
  return server
}

function block(name: string) {
  const element = document.querySelector<HTMLElement>(`[data-tour="pdl-${name}"]`)
  if (!element) throw new Error(`Bloc manquant : ${name}`)
  return within(element)
}
const power = () => block('power').getByRole('combobox')
const ranges = () => block('offpeak').getAllByRole('combobox')
const start = (range: number) => ranges()[4 * range]
const saturday = () => block('offpeak-full-days').getByRole('checkbox', { name: 'Sam' })
const seasons = () => screen.getByRole('checkbox', { name: /saisonnières/ })
const change = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } })

function refusal(status: number, detail: string) {
  const config = { headers: new AxiosHeaders() }
  return new AxiosError(`HTTP ${status}`, undefined, config, undefined, {
    status, statusText: '', data: { detail }, headers: {}, config,
  })
}

function visible(element: HTMLElement) {
  try {
    expect(element).toBeVisible()
    return true
  } catch {
    return false
  }
}

function messageVisible(text: string) {
  return toast.error.mock.calls.some(([message]) => String(message).includes(text))
    || screen.queryAllByText(text, { exact: false }).some(visible)
}

async function respond(action: () => void) {
  await act(async () => { action() })
  await advance(10)
}

async function drain(server: ContractServer) {
  await advance(510)
  while (server.pending.length) {
    await respond(server.pending[0].accept)
    await advance(510)
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ shouldAdvanceTime: true })
})
afterEach(() => {
  vi.useRealTimers()
  onlineManager.setOnline(true)
})

describe('Contrat du PDL', () => {
  it.each([
    ['puissance', 403, 'Puissance refusée par le fournisseur'],
    ['plage', 404, 'Plage inconnue de la passerelle'],
    ['jour', 429, 'Quota de modifications atteint'],
    ['saisons', 502, 'Service saisonnier indisponible'],
  ] as const)('affiche le détail du refus pour %s', async (field, status, detail) => {
    const server = await mount()
    if (field === 'puissance') change(power(), '6')
    if (field === 'plage') change(start(0), '23')
    if (field === 'jour') fireEvent.click(saturday())
    if (field === 'saisons') {
      fireEvent.click(seasons())
      fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    }
    await advance(510)
    expect(server.pending.length).toBeGreaterThan(0)
    await respond(() => server.pending[0].refuse(refusal(status, detail)))
    expect.soft(messageVisible(detail), detail).toBe(true)
    if (field === 'puissance') expect(power()).toHaveValue('9')
    if (field === 'plage') expect(start(0)).toHaveValue('22')
    if (field === 'jour') expect(saturday()).not.toBeChecked()
  })

  it('témoin : signale une erreur réseau même sans detail', async () => {
    const server = await mount()
    const texts = () => screen.queryAllByText(/\S/).map(el => getNodeText(el).trim())
    const initial = texts()
    change(power(), '6')
    await advance(510)
    const previous = new Set([...initial, ...texts()])
    await respond(() => server.pending[0].refuse(new AxiosError('Network Error', 'ERR_NETWORK')))
    const newMessage = screen.queryAllByText(/\S/).some(el =>
      !previous.has(getNodeText(el).trim()) && visible(el))
    expect(toast.error.mock.calls.some(([msg]) => typeof msg === 'string' && msg.trim()) || newMessage).toBe(true)
  })

  it('enregistre puissance et plage saisies dans les mêmes 500 ms', async () => {
    const server = await mount()
    change(power(), '6')
    change(start(0), '23')
    await drain(server)
    expect(server.power).toBe(6)
    expect(server.hours.ranges).toEqual(['23:00-06:00', '13:00-15:00'])
  })

  it('préserve la seconde plage au rechargement de la première', async () => {
    const server = await mount()
    change(start(0), '23')
    await advance(510)
    expect(server.pending.length).toBeGreaterThan(0)
    change(start(1), '14')
    await respond(server.pending[0].accept)
    expect.soft(start(1)).toHaveValue('14')
    await drain(server)
    expect(server.hours.ranges).toEqual(['23:00-06:00', '14:00-15:00'])
  })

  it('conserve la dernière puissance même si la première réponse tarde', async () => {
    const server = await mount()
    change(power(), '6')
    await advance(510)
    const first = server.pending[0]
    change(power(), '12')
    await advance(510)
    // Si les requêtes se chevauchent, la seconde aboutit en premier.
    if (server.pending[1]) await respond(server.pending[1].accept)
    await respond(first.accept)
    expect.soft(power()).toHaveValue('12')
    await drain(server)
    expect.soft(power()).toHaveValue('12')
    expect(server.power).toBe(12)
  })

  it('sérialise les envois de la carte et de l’éditeur pour le même PDL', async () => {
    const server = await mount()
    change(power(), '6')
    await advance(510)
    fireEvent.click(seasons())
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await drain(server)
    expect(server.power).toBe(6)
    expect(server.hours.seasons).toBeTruthy()
    expect(server.maxConcurrent).toBe(1)
  })

  it('garde la nouvelle plage lors de l’enregistrement du samedi', async () => {
    const server = await mount()
    change(start(0), '23')
    await advance(510)
    expect(server.pending.length).toBeGreaterThan(0)
    fireEvent.click(saturday())
    await drain(server)
    expect(server.hours).toMatchObject({ ranges: ['23:00-06:00', '13:00-15:00'], full_offpeak_weekdays: [5] })
  })

  it.each(['jour', 'saisons'])('ne renvoie pas une plage périmée avec %s : elle a changé dans un autre onglet', async (field) => {
    const server = await mount()
    server.hours.ranges = ['23:00-06:00']
    if (field === 'jour') fireEvent.click(saturday())
    else {
      fireEvent.click(seasons())
      fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    }
    await drain(server)
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    expect(server.hours.ranges).toEqual(['23:00-06:00'])
  })

  it('en mode serveur, le jour part avec les plages, que le serveur effacerait sans elles', async () => {
    const server = await mount({}, false)
    fireEvent.click(saturday())
    await drain(server)
    expect(server.hours).toEqual({ ranges: ['22:00-06:00', '13:00-15:00'], full_offpeak_weekdays: [5] })
  })

  it('prévient quand la dernière plage remplie est retirée : rien n’est enregistré', async () => {
    const server = await mount()
    fireEvent.click(block('offpeak').getAllByRole('button', { name: /ajouter/i })[0])
    for (let i = 0; i < 2; i++) fireEvent.click(block('offpeak').getAllByRole('button', { name: /supprimer/i })[0])
    await drain(server)
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
    expect(toast.warning).toHaveBeenCalledTimes(1)
  })

  it('hors connexion, refuse la saisie au lieu de l’envoyer plus tard', async () => {
    const server = await mount()
    onlineManager.setOnline(false)
    change(power(), '6')
    await advance(510)
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    await respond(() => server.pending[0].refuse(new AxiosError('Network Error', 'ERR_NETWORK')))
    expect(power()).toHaveValue('9')
    expect(toast.error).toHaveBeenCalledTimes(1)
  })

  it('garde les saisons en cours de saisie quand une plage habituelle s’enregistre', async () => {
    const server = await mount()
    fireEvent.click(seasons())
    change(start(0), '23')
    await drain(server)
    expect(server.hours.ranges).toEqual(['23:00-06:00', '13:00-15:00'])
    expect(seasons()).toBeChecked()
  })

  it('garde une ligne ajoutée quand la puissance s’enregistre', async () => {
    const server = await mount()
    fireEvent.click(block('offpeak').getAllByRole('button', { name: /ajouter/i })[0])
    const added = ranges().length
    change(power(), '6')
    await drain(server)
    expect(ranges()).toHaveLength(added)
  })

  it('témoin : poursuit la sauvegarde du choix récent après un refus', async () => {
    const server = await mount()
    change(power(), '6')
    await advance(510)
    change(power(), '12')
    await advance(510)
    await respond(() => server.pending[0].refuse(refusal(504, 'Passerelle trop lente')))
    expect(power()).toHaveValue('12')
    await drain(server)
    expect(server.power).toBe(12)
    expect(power()).toHaveValue('12')
  })

  it('refuse la puissance sans perdre la plage qui attend son tour', async () => {
    const server = await mount()
    change(power(), '6')
    await advance(510)
    change(start(0), '23')
    await respond(() => server.pending[0].refuse(refusal(502, 'Passerelle indisponible')))
    expect.soft(power()).toHaveValue('9')
    expect.soft(start(0)).toHaveValue('23')
    await drain(server)
    expect(power()).toHaveValue('9')
    expect(start(0)).toHaveValue('23')
    expect(server.power).toBe(9)
    expect(server.hours.ranges).toEqual(['23:00-06:00', '13:00-15:00'])
  })

  it('limite la lecture seule du PDL partagé à la puissance et aux plages habituelles', async () => {
    const server = await mount({ shared_owner_email: 'client@example.test' })
    expect.soft(power()).toBeDisabled()
    for (const field of ranges()) expect.soft(field).toBeDisabled()
    for (const button of block('offpeak').queryAllByRole('button', { name: /ajouter|supprimer/i })) {
      expect.soft(button).toBeDisabled()
    }
    expect.soft(screen.queryAllByText(/lecture seule/i).some(visible), 'Mention lecture seule').toBe(true)
    expect(seasons()).toBeEnabled()
    expect(saturday()).toBeEnabled()
    fireEvent.click(saturday())
    await drain(server)
    expect(server.hours.full_offpeak_weekdays).toEqual([5])
  })

  it('témoin : permet de modifier le contrat du PDL non partagé', async () => {
    await mount()
    expect(power()).toBeEnabled()
    for (const field of ranges()) expect(field).toBeEnabled()
    expect(block('offpeak').getByRole('button', { name: /ajouter/i })).toBeEnabled()
    for (const button of block('offpeak').getAllByRole('button', { name: /supprimer/i })) expect(button).toBeEnabled()
  })

  const mention = /horaires fixés par l['’]offre Zen Flex/i
  it.each(['saison', 'flex'])('indique les horaires Zen Flex en mode client pour %s', async id => {
    await mount({ selected_offer_id: id })
    expect(screen.queryAllByText(mention).some(visible), 'Mention Zen Flex').toBe(true)
  })
  it.each([
    ['en mode serveur', 'saison', false],
    ['avec une offre HC_HP', 'standard', true],
    ['sans offre', undefined, true],
  ] as const)('témoin : omet la mention Zen Flex %s', async (_, id, clientMode) => {
    await mount({ selected_offer_id: id }, clientMode)
    expect(screen.queryByText(mention)).not.toBeInTheDocument()
  })

  it('témoin : en mode serveur, transmet une fois la puissance après 500 ms', async () => {
    const server = await mount({}, false)
    change(power(), '6')
    await advance(400)
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
    await advance(100)
    expect(pdlApi.updateContract).toHaveBeenCalledWith('pdl-test', { subscribed_power: 6 })
    await drain(server)
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    expect(server.power).toBe(6)
  })
})
