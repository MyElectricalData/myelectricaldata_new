import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { energyApi, type EnergyOffer } from '@/api/energy'
import { useAllOffersState } from '../hooks/useAllOffersState'
import { useOfferSubmission } from '../hooks/useOfferSubmission'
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

const timestamp = '2026-08-31T22:30:00Z'
const ouverte: EnergyOffer = {
  id: 'o6', provider_id: 'edf', name: 'Nom', offer_type: 'BASE', power_kva: 6,
  subscription_price: 16, base_price: 0.25, valid_from: '2026-07-31T22:00:00+00:00', is_active: true,
}
const close = { ...ouverte, valid_to: '2026-08-31T21:59:59+00:00' }

async function monter(offre: EnergyOffer = ouverte) {
  vi.mocked(energyApi.getOffers).mockResolvedValue({ success: true, timestamp, data: [offre] })
  const client = createTestQueryClient()
  const { result } = renderHook(function useContribution() {
    const state = useAllOffersState()
    return { state, submission: useOfferSubmission(state) }
  }, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  })
  await waitFor(() => expect(result.current.state.filterOfferType).toBe('BASE'))

  function modifier(champs: Record<string, string>) {
    act(() => result.current.state.setEditedOffers({ [offre.id]: champs }))
  }

  async function envoyer() {
    act(() => result.current.state.setPriceSheetUrl('https://example.org/grille.pdf'))
    await act(async () => { await result.current.submission.submitAllModifications(false) })
    expect(energyApi.submitContributionBatch).toHaveBeenCalledTimes(1)
    return vi.mocked(energyApi.submitContributionBatch).mock.calls[0][0]
  }

  return { result, modifier, envoyer }
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, contribution depuis %s', zone => {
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

  it('conserve l’instant du 1er août si seul le prix change', async () => {
    const { modifier, envoyer } = await monter()
    modifier({ base_price: '0.28' })
    expect(await envoyer()).toMatchObject([{
      contribution_type: 'UPDATE_OFFER', existing_offer_id: 'o6',
      valid_from: '2026-07-31T22:00:00+00:00', pricing_data: { base_price: 0.28 },
    }])
  })

  it('rend les instants d’origine si les dates reviennent au jour affiché', async () => {
    const { modifier, envoyer } = await monter(close)
    modifier({ base_price: '0.28', valid_from: '2026-08-01', valid_to: '2026-08-31' })
    const [contribution] = await envoyer()
    expect.soft(contribution.valid_from).toBe('2026-07-31T22:00:00+00:00')
    expect(contribution.pricing_data).not.toHaveProperty('valid_to')
  })

  it.each([
    { offre: ouverte, champ: 'valid_from', jour: '2026-08-01' },
    { offre: close, champ: 'valid_to', jour: '2026-08-31' },
  ])('ignore la date affichée pour $champ', async ({ offre, champ, jour }) => {
    const { result, modifier } = await monter(offre)
    modifier({ [champ]: jour })
    expect.soft(result.current.state.isOfferModified(offre)).toBe(false)
    expect(result.current.state.totalModificationsCount).toBe(0)
  })

  it('détecte le début avancé au 31 juillet', async () => {
    const { result, modifier } = await monter()
    modifier({ valid_from: '2026-07-31' })
    expect(result.current.state.isOfferModified(ouverte)).toBe(true)
  })

  it('détecte une fin effacée', async () => {
    const { result, modifier } = await monter(close)
    modifier({ valid_to: '' })
    expect(result.current.state.isOfferModified(close)).toBe(true)
  })

  it('clôt l’offre si le début reste au 1er août', async () => {
    const { modifier, envoyer } = await monter()
    modifier({ valid_from: '2026-08-01', valid_to: '2026-09-14' })
    const contributions = await envoyer()
    expect.soft(contributions).toMatchObject([{
      contribution_type: 'UPDATE_OFFER', existing_offer_id: 'o6', pricing_data: { valid_to: '2026-09-14' },
    }])
    const jour = new Date(contributions[0].valid_from ?? '').toLocaleDateString('sv-SE', { timeZone: 'Europe/Paris' })
    expect(jour).toBe('2026-08-01')
  })

  it('ajoute une période historique distincte', async () => {
    const { modifier, envoyer } = await monter()
    modifier({ valid_from: '2026-03-16', valid_to: '2026-07-31' })
    expect(await envoyer()).toMatchObject([{
      contribution_type: 'NEW_OFFER', valid_from: '2026-03-16', pricing_data: { valid_to: '2026-07-31' },
    }])
  })

  it.each([
    { offre: ouverte, cle: 'Nom##2026-08-01##active' },
    { offre: close, cle: 'Nom##2026-08-01##2026-08-31' },
  ])('regroupe sous la clé $cle', async ({ offre, cle }) => {
    const { result } = await monter(offre)
    expect(Object.keys(result.current.state.groupedOffers)).toEqual([cle])
  })

  it('date la suppression du 1er septembre à Paris', async () => {
    const { result, envoyer } = await monter()
    const [groupName] = Object.keys(result.current.state.groupedOffers)
    act(() => result.current.state.setPowersToRemove([{ power: 6, groupName }]))
    expect(await envoyer()).toMatchObject([{
      contribution_type: 'UPDATE_OFFER', existing_offer_id: 'o6', valid_from: '2026-09-01',
    }])
  })

  it('date la nouvelle puissance sans date du 1er septembre à Paris', async () => {
    const { result, envoyer } = await monter()
    act(() => result.current.state.setNewPowersData([{
      power: 9, fields: { subscription_price: '19', base_price: '0.25' },
    }]))
    expect(await envoyer()).toMatchObject([{
      contribution_type: 'NEW_OFFER', power_kva: 9, valid_from: '2026-09-01',
    }])
  })

  it('date du 1er septembre le groupe sans date, l’offre obsolète, le renommage et le fournisseur supprimé', async () => {
    const { result, envoyer } = await monter()
    act(() => {
      result.current.state.setNewGroups([{
        name: 'Vert', validFrom: '', validTo: '', powers: [{ power: 9, fields: { subscription_price: '19', base_price: '0.25' } }],
      }])
      result.current.state.setDeprecatedOffers([{ offer_type: 'BASE', offer_name: 'Nom', offer_ids: ['o6'], warning: 'Plus vendue' }])
      result.current.state.setEditedOfferNames({ 'Nom::BASE': 'Nouveau nom' })
      result.current.state.setProvidersToRemove(['edf'])
    })
    const contributions = await envoyer()
    expect.soft(contributions.map(c => c.offer_name)).toEqual([
      '[SUPPRESSION] Nom (BASE)', 'Vert - 9 kVA', expect.stringMatching(/^\[RENOMMAGE\] Nouveau nom/), '[SUPPRESSION FOURNISSEUR] EDF',
    ])
    expect(contributions.map(c => c.valid_from)).toEqual(['2026-09-01', '2026-09-01', '2026-09-01', '2026-09-01'])
  })
})
