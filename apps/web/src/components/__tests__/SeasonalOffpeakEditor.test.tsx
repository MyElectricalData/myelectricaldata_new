import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// MED-146 : une saison laissée sans plage suit les plages habituelles, elle n'en devient pas une copie

const { pdlApi, toast } = vi.hoisted(() => ({
  pdlApi: { updateContract: vi.fn(() => Promise.resolve({ success: true })) },
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/api/pdl', () => ({ pdlApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))

import SeasonalOffpeakEditor from '@/components/SeasonalOffpeakEditor'

const renderEditor = (offpeakHours: unknown, disabled = false) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(<SeasonalOffpeakEditor pdlId="PDL1" offpeakHours={offpeakHours} disabled={disabled} />, { wrapper })
}

describe('SeasonalOffpeakEditor', () => {
  beforeEach(() => vi.clearAllMocks())

  it("rouvre une saison vide vide et l'enregistre vide (elle suit les plages habituelles)", async () => {
    renderEditor({ ranges: ['22:00-06:00'], seasons: { since: '2026-11-01', winter: ['00:00-06:00'], summer: [] } })

    // l'été n'affiche aucune plage (et non une copie de 22h-6h)
    expect(screen.getByText('Aucune plage : heures creuses habituelles')).toBeTruthy()
    fireEvent.click(screen.getByText('Enregistrer'))

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.seasons).toEqual({ since: '2026-11-01', winter: ['00:00-06:00'], summer: [] })
    expect(payload.offpeak_hours.ranges).toEqual(['22:00-06:00'])
  })

  it('première saisie : les deux saisons partent des plages habituelles', () => {
    renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: /saisonnières/ }))

    expect(screen.queryByText('Aucune plage : heures creuses habituelles')).toBeNull()
    expect(screen.getAllByDisplayValue('22:00')).toHaveLength(2)
  })

  it('enregistrer les saisons garde les jours entièrement HC déjà enregistrés', async () => {
    renderEditor({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [2], seasons: { since: null, winter: ['22:00-06:00'], summer: [] } })

    fireEvent.click(screen.getByText('Enregistrer'))

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.full_offpeak_weekdays).toEqual([2])
  })
})

describe('jours entièrement HC : enregistrement auto', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    pdlApi.updateContract.mockReset().mockImplementation(() => Promise.resolve({ success: true }))
    vi.useFakeTimers({ shouldAdvanceTime: true })
  })

  afterEach(() => vi.useRealTimers())

  // F1, RED : le dernier jour décoché doit être transmis explicitement.
  it('enregistre une liste vide après avoir décoché le dernier jour entièrement HC', async () => {
    renderEditor({
      ranges: ['22:00-06:00'],
      autre_cle: 'conservée',
      full_offpeak_weekdays: [2],
      seasons: { since: null, winter: ['22:00-06:00'], summer: ['22:00-06:00'] },
    })

    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    await act(async () => { vi.advanceTimersByTime(500) })

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours).toEqual({ ranges: ['22:00-06:00'], autre_cle: 'conservée', full_offpeak_weekdays: [] })
    expect('seasons' in payload.offpeak_hours).toBe(false)
  })

  // F2 (MED-230) : contrat HC simple, sans saisons. Les jours se règlent sans activer les saisons,
  // et leur enregistrement n'envoie pas la clé seasons (les saisons existantes sont gardées par le backend).
  it('règle les jours entièrement HC sans activer les saisons', async () => {
    renderEditor({ ranges: ['22:00-06:00'] })

    expect(screen.getByRole('checkbox', { name: /saisonnières/ })).toHaveProperty('checked', false)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Sam' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Dim' }))
    await act(async () => { vi.advanceTimersByTime(500) })

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours).toEqual({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6] })
    expect('seasons' in payload.offpeak_hours).toBe(false)
  })

  // Revue Codex : enregistrer les jours ne réinitialise pas les plages saisonnières en cours de saisie
  it('enregistrer les jours garde les plages saisonnières modifiées et pas encore enregistrées', async () => {
    const saved = { ranges: ['22:00-06:00'], seasons: { since: null, winter: ['22:00-06:00'], summer: ['11:00-17:00'] } }
    const view = renderEditor(saved)
    const winterStart = screen.getAllByDisplayValue('22:00')[0]
    fireEvent.change(winterStart, { target: { value: '23:00' } })
    expect(screen.getAllByDisplayValue('23:00')).toHaveLength(1)

    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    await act(async () => { vi.advanceTimersByTime(500) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))

    // Le PDL est rechargé avec les jours enregistrés : les saisons en cours de saisie restent
    view.rerender(<SeasonalOffpeakEditor pdlId="PDL1" offpeakHours={{ ...saved, full_offpeak_weekdays: [2] }} />)
    expect(screen.getAllByDisplayValue('23:00')).toHaveLength(1)
    expect((screen.getByRole('checkbox', { name: 'Mer' }) as HTMLInputElement).checked).toBe(true)
  })

  it('ne propose plus de bouton pour enregistrer les jours', () => {
    renderEditor({ ranges: ['22:00-06:00'] })
    expect(screen.queryByText('Enregistrer les jours')).toBeNull()
  })

  it('enregistre après 500 ms et pas avant', async () => {
    renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    // marge de 100 ms : shouldAdvanceTime fait aussi avancer l'horloge simulée avec le temps réel
    await act(async () => { vi.advanceTimersByTime(400) })
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
    await act(async () => { vi.advanceTimersByTime(100) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    expect(pdlApi.updateContract).toHaveBeenCalledWith('PDL1', {
      offpeak_hours: { ranges: ['22:00-06:00'], full_offpeak_weekdays: [2] },
    })
  })

  it('regroupe les clics rapides et trie les jours enregistrés', async () => {
    renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Dim' }))
    await act(async () => { vi.advanceTimersByTime(200) })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Sam' }))
    // 600 ms après Dim, 400 ms après Sam : sans regroupement, Dim seul serait déjà parti
    await act(async () => { vi.advanceTimersByTime(400) })
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
    await act(async () => { vi.advanceTimersByTime(100) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    expect(pdlApi.updateContract).toHaveBeenCalledWith('PDL1', {
      offpeak_hours: { ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6] },
    })
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
  })

  // Revue MED-250 (Codex #3) : « Enregistré automatiquement » doit tenir même si la carte se ferme avant 500 ms
  it("envoie aussitôt le choix en attente au démontage, une seule fois", async () => {
    const view = renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    await act(async () => { vi.advanceTimersByTime(400) })
    view.unmount()
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.full_offpeak_weekdays).toEqual([2])
  })

  it("n'envoie rien au démontage quand aucun choix n'est en attente", async () => {
    const view = renderEditor({ ranges: ['22:00-06:00'] })
    view.unmount()
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
  })

  // Revue MED-250 (Codex #1) : un second envoi attend la fin du premier, l'ordre des clics est gardé
  it("n'envoie pas un second enregistrement tant que le premier est en cours", async () => {
    let finishFirst: (v: { success: boolean }) => void = () => {}
    pdlApi.updateContract
      .mockImplementationOnce(() => new Promise((resolve) => { finishFirst = resolve }))
      .mockImplementation(() => Promise.resolve({ success: true }))
    renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Sam' }))
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(pdlApi.updateContract).toHaveBeenCalledTimes(1)
    await act(async () => { finishFirst({ success: true }) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(2))
    const calls = pdlApi.updateContract.mock.calls as unknown as [string, { offpeak_hours: Record<string, unknown> }][]
    expect(calls.map(([, p]) => p.offpeak_hours.full_offpeak_weekdays)).toEqual([[2], [2, 5]])
  })

  // Revue MED-250 (Codex #2) : l'échec d'un ancien envoi ne remet pas les cases en arrière
  it("garde le choix plus récent à l'écran quand un ancien envoi échoue", async () => {
    let failFirst: (e: Error) => void = () => {}
    pdlApi.updateContract
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { failFirst = reject }))
      .mockImplementation(() => Promise.resolve({ success: true }))
    renderEditor({ ranges: ['22:00-06:00'] })
    const mercredi = screen.getByRole('checkbox', { name: 'Mer' }) as HTMLInputElement
    const samedi = screen.getByRole('checkbox', { name: 'Sam' }) as HTMLInputElement
    fireEvent.click(mercredi)
    await act(async () => { vi.advanceTimersByTime(500) })
    fireEvent.click(samedi)
    await act(async () => { failFirst(new Error('boom')) })
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(mercredi.checked).toBe(true)
    expect(samedi.checked).toBe(true)
    await act(async () => { vi.advanceTimersByTime(500) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(2))
    const [, payload] = pdlApi.updateContract.mock.calls[1] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.full_offpeak_weekdays).toEqual([2, 5])
  })

  it("une relecture du PDL n'efface pas un choix encore en attente d'envoi", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrap = (hours: unknown) => (
      <QueryClientProvider client={client}><SeasonalOffpeakEditor pdlId="PDL1" offpeakHours={hours} /></QueryClientProvider>
    )
    const view = render(wrap({ ranges: ['22:00-06:00'] }))
    const samedi = screen.getByRole('checkbox', { name: 'Sam' }) as HTMLInputElement
    fireEvent.click(samedi)
    // relecture arrivée pendant l'attente, avec des jours enregistrés différents
    view.rerender(wrap({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [2] }))
    expect(samedi.checked).toBe(true)
    await act(async () => { vi.advanceTimersByTime(500) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    // confirmée par le serveur, la valeur relue reprend la main
    view.rerender(wrap({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [5] }))
    await waitFor(() => expect(samedi.checked).toBe(true))
    expect((screen.getByRole('checkbox', { name: 'Mer' }) as HTMLInputElement).checked).toBe(false)
  })

  it("ne montre pas de toast de succès après l'enregistrement", async () => {
    renderEditor({ ranges: ['22:00-06:00'] })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    await act(async () => { vi.advanceTimersByTime(500) })
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    expect(toast.success).not.toHaveBeenCalled()
  })

  it("affiche une erreur et restaure les jours enregistrés en cas d'échec", async () => {
    pdlApi.updateContract.mockImplementationOnce(() => Promise.reject(new Error('boom')))
    renderEditor({ ranges: ['22:00-06:00'] })
    const mercredi = screen.getByRole('checkbox', { name: 'Mer' }) as HTMLInputElement
    fireEvent.click(mercredi)
    expect(mercredi.checked).toBe(true)
    await act(async () => { vi.advanceTimersByTime(500) })
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Les jours entièrement en heures creuses n'ont pas pu être enregistrés"))
    expect(mercredi.checked).toBe(false)
  })

  it('ne lance aucun enregistrement si le composant est désactivé', async () => {
    renderEditor({ ranges: ['22:00-06:00'] }, true)
    const mercredi = screen.getByRole('checkbox', { name: 'Mer' }) as HTMLInputElement
    expect(mercredi.disabled).toBe(true)
    fireEvent.click(mercredi)
    await act(async () => { vi.advanceTimersByTime(500) })
    // jsdom coche une case désactivée au clic (un navigateur non) : seul l'absence d'appel compte ici
    expect(pdlApi.updateContract).not.toHaveBeenCalled()
  })

  it("affiche le libellé et l'icône CalendarDays dans le bloc des jours", () => {
    const view = renderEditor({ ranges: ['22:00-06:00'] })
    const bloc = view.container.querySelector('[data-tour="pdl-offpeak-full-days"]')
    expect(bloc).not.toBeNull()
    if (!bloc) throw new Error('Bloc des jours introuvable')
    expect(within(bloc as HTMLElement).getByText('Jours entièrement en heures creuses')).toBeTruthy()
    expect(bloc.querySelector('svg.lucide-calendar-days')).not.toBeNull()
  })
})
