// MED-322 sur MED-335 : l'offre EJP s'exporte et se réimporte sans clôture ni doublon
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { energyApi, type EnergyOffer } from '@/api/energy'
import { useAllOffersState } from '../hooks/useAllOffersState'
import { useOfferSubmission } from '../hooks/useOfferSubmission'
import { useAIImport } from '../hooks/useAIImport'
import { createTestQueryClient } from './test-helpers'

vi.mock('@/api/energy', () => ({
  energyApi: { getProviders: vi.fn(), getOffers: vi.fn(), submitContributionBatch: vi.fn() },
}))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn(async () => []) } }))
vi.mock('@/hooks/usePermissions', () => ({
  usePermissions: () => ({ isAdmin: () => false, isModerator: () => false, hasPermission: () => false }),
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

const timestamp = '2027-01-01T10:00:00Z'
// Grille EDF du 1er août 2026 : puissance, abonnement mensuel
const GRILLE: [number, number][] = [[9, 19.52], [12, 23.14], [15, 26.81], [18, 30.37], [36, 52.6]]

const ligne = (id: string, power_kva: number, subscription_price: number, ejp_normal: number, ejp_peak: number,
  valid_from: string, valid_to?: string): EnergyOffer => ({
  id, provider_id: 'edf', name: 'EJP', offer_type: 'EJP', power_kva, subscription_price, ejp_normal, ejp_peak,
  valid_from, valid_to, is_active: true,
})
// Les 5 lignes closes du catalogue : ouvertes et closes le même jour de Paris (06/02/2026)
const closes = GRILLE.map(([kva, abonnement]) => ligne(`close${kva}`, kva, abonnement - 0.3, 0.1781, 0.344,
  '2026-02-05T23:00:00+00:00', '2026-02-06T15:25:07.822408+00:00'))
const aout = GRILLE.map(([kva, abonnement]) => ligne(`aout${kva}`, kva, abonnement, 0.1789, 0.4324,
  '2026-07-31T22:00:00+00:00'))

const fiche = {
  provider_name: 'EDF',
  offers: [{
    offer_name: 'EJP', offer_type: 'EJP', valid_from: '2026-08-01',
    power_variants: GRILLE.map(([power_kva, subscription_price]) => ({
      power_kva, subscription_price, ejp_normal: 0.1789, ejp_peak: 0.4324,
    })),
  }],
}

async function monter(enBase: EnergyOffer[]) {
  vi.mocked(energyApi.getOffers).mockResolvedValue({ success: true, timestamp, data: enBase })
  const client = createTestQueryClient()
  const { result } = renderHook(function useContribution() {
    const state = useAllOffersState()
    return { state, ai: useAIImport(state), submission: useOfferSubmission(state) }
  }, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  })
  await waitFor(() => expect(result.current.state.filterOfferType).toBe('EJP'))

  async function importer(données: object) {
    act(() => result.current.ai.setAiJsonInput(JSON.stringify(données)))
    await act(async () => { await result.current.ai.importAIJson() })
    expect(result.current.ai.aiImportResult).toMatchObject({ success: true })
    return result.current.state
  }

  async function envoyer() {
    act(() => result.current.state.setPriceSheetUrl('https://example.org/grille.pdf'))
    await act(async () => { await result.current.submission.submitAllModifications(false) })
    expect(energyApi.submitContributionBatch).toHaveBeenCalledTimes(1)
    return vi.mocked(energyApi.submitContributionBatch).mock.calls[0][0]
  }

  return { importer, envoyer, exporter: result.current.state.buildOfferExportJson }
}

describe.each(['Europe/Paris', 'UTC'])('MED-322, import d’une offre EJP depuis %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(timestamp))
    vi.clearAllMocks()
    vi.mocked(energyApi.getProviders).mockResolvedValue({ success: true, timestamp, data: [{ id: 'edf', name: 'EDF' }] })
    vi.mocked(energyApi.submitContributionBatch).mockImplementation(async contributions => ({
      success: true, timestamp, data: { created: contributions.length, errors: 0 },
    }))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it('réimporte l’export du catalogue sans clôture, doublon ni modification', async () => {
    const { exporter, importer } = await monter([...closes, ...aout])
    const export_ = exporter([...closes, ...aout], 'EDF')
    // Les deux grilles sont dans l'export : la close (un seul jour) et celle d'août
    expect(export_).toMatchObject({ offers: expect.arrayContaining([
      expect.objectContaining({ offer_type: 'EJP', valid_from: '2026-02-06', valid_until: '2026-02-06' }),
      expect.objectContaining({ offer_type: 'EJP', valid_from: '2026-08-01' }),
    ]) })
    const état = await importer(export_)
    expect.soft(état.editedOffers).toEqual({})
    expect.soft(état.newPowersData).toEqual([])
    expect.soft(état.newGroups).toMatchObject([{ alreadyInDb: true, validFrom: '2026-02-06', validTo: '2026-02-06' }])
    expect.soft(état.unchangedOfferIds).toEqual(new Set(aout.map(o => o.id)))
    expect(état.totalModificationsCount).toBe(0)
  })

  it('ajoute la grille d’août à côté des lignes closes sans les toucher', async () => {
    const { importer, envoyer } = await monter(closes)
    await importer(fiche)
    const contributions = await envoyer()
    expect.soft(contributions.map(c => c.contribution_type)).toEqual(Array(5).fill('NEW_OFFER'))
    expect.soft(contributions.map(c => c.existing_offer_id).filter(Boolean)).toEqual([])
    expect(contributions.map(c => c.power_kva)).toEqual([9, 12, 15, 18, 36])
    for (const c of contributions) {
      expect.soft(c).toMatchObject({ offer_type: 'EJP', valid_from: '2026-08-01' })
      expect.soft(c.pricing_data).toMatchObject({ ejp_normal: 0.1789, ejp_peak: 0.4324 })
    }
  })

  it('reconnaît la grille d’août déjà au catalogue', async () => {
    const { importer } = await monter([...closes, ...aout])
    const état = await importer(fiche)
    expect.soft(état.editedOffers).toEqual({})
    expect.soft(état.newPowersData).toEqual([])
    expect.soft(état.unchangedOfferIds).toEqual(new Set(aout.map(o => o.id)))
    expect(état.totalModificationsCount).toBe(0)
  })
})
