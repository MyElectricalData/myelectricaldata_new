import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// MED-146 : une saison laissée sans plage suit les plages habituelles, elle n'en devient pas une copie

const { pdlApi, toast } = vi.hoisted(() => ({
  pdlApi: { updateContract: vi.fn(() => Promise.resolve({ success: true })) },
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('@/api/pdl', () => ({ pdlApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))

import SeasonalOffpeakEditor from '@/components/SeasonalOffpeakEditor'

const renderEditor = (offpeakHours: unknown) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(<SeasonalOffpeakEditor pdlId="PDL1" offpeakHours={offpeakHours} />, { wrapper })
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

  // F1, RED : le dernier jour décoché doit être transmis explicitement.
  it('enregistre une liste vide après avoir décoché le dernier jour entièrement HC', async () => {
    renderEditor({
      ranges: ['22:00-06:00'],
      full_offpeak_weekdays: [2],
      seasons: { since: null, winter: ['22:00-06:00'], summer: ['22:00-06:00'] },
    })

    fireEvent.click(screen.getByRole('checkbox', { name: 'Mer' }))
    fireEvent.click(screen.getByText('Enregistrer les jours'))

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.full_offpeak_weekdays).toEqual([])
  })

  // F2 (MED-230) : contrat HC simple, sans saisons. Les jours se règlent sans activer les saisons,
  // et leur enregistrement n'envoie pas la clé seasons (les saisons existantes sont gardées par le backend).
  it('règle les jours entièrement HC sans activer les saisons', async () => {
    renderEditor({ ranges: ['22:00-06:00'] })

    expect(screen.getByRole('checkbox', { name: /saisonnières/ })).toHaveProperty('checked', false)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Sam' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Dim' }))
    fireEvent.click(screen.getByText('Enregistrer les jours'))

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours).toEqual({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6] })
    expect('seasons' in payload.offpeak_hours).toBe(false)
  })

  it('enregistrer les saisons garde les jours entièrement HC déjà enregistrés', async () => {
    renderEditor({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [2], seasons: { since: null, winter: ['22:00-06:00'], summer: [] } })

    fireEvent.click(screen.getByText('Enregistrer'))

    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))
    const [, payload] = pdlApi.updateContract.mock.calls[0] as unknown as [string, { offpeak_hours: Record<string, unknown> }]
    expect(payload.offpeak_hours.full_offpeak_weekdays).toEqual([2])
  })

  // Revue Codex : enregistrer les jours ne réinitialise pas les plages saisonnières en cours de saisie
  it('enregistrer les jours garde les plages saisonnières modifiées et pas encore enregistrées', async () => {
    const saved = { ranges: ['22:00-06:00'], seasons: { since: null, winter: ['22:00-06:00'], summer: ['11:00-17:00'] } }
    const view = renderEditor(saved)
    const winterStart = screen.getAllByDisplayValue('22:00')[0]
    fireEvent.change(winterStart, { target: { value: '23:00' } })
    expect(screen.getAllByDisplayValue('23:00')).toHaveLength(1)

    fireEvent.click(screen.getByLabelText('Mer'))
    fireEvent.click(screen.getByText('Enregistrer les jours'))
    await waitFor(() => expect(pdlApi.updateContract).toHaveBeenCalledTimes(1))

    // Le PDL est rechargé avec les jours enregistrés : les saisons en cours de saisie restent
    view.rerender(<SeasonalOffpeakEditor pdlId="PDL1" offpeakHours={{ ...saved, full_offpeak_weekdays: [2] }} />)
    expect(screen.getAllByDisplayValue('23:00')).toHaveLength(1)
    expect((screen.getByLabelText('Mer') as HTMLInputElement).checked).toBe(true)
  })
})
