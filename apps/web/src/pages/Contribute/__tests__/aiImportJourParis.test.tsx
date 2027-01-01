import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { energyApi, type EnergyOffer } from '@/api/energy'
import { useAllOffersState } from '../hooks/useAllOffersState'
import { useOfferSubmission } from '../hooks/useOfferSubmission'
import { createTestQueryClient } from './test-helpers'
import { useAIImport } from '../hooks/useAIImport'
import { generateAIPrompt } from '../utils/aiPrompt'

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
const début = '2026-07-31T22:00:00+00:00'
const fin = '2026-08-31T21:59:59+00:00'
const puissances = [3, 6, 9]
const offres: EnergyOffer[] = puissances.map(power_kva => ({
  id: `f${power_kva}`, provider_id: 'edf', name: 'Flex', offer_type: 'BASE', power_kva,
  subscription_price: 10 + power_kva, base_price: 0.25, valid_from: début, is_active: true,
}))

function grille(valid_from: string, { prix = 0.25, variantes = puissances, valid_until = '' } = {}) {
  return {
    provider_name: 'EDF',
    offers: [{
      offer_name: 'Flex', offer_type: 'BASE', valid_from,
      ...(valid_until && { deprecated: true, valid_until }),
      power_variants: variantes.map(power_kva => ({
        power_kva, subscription_price: 10 + power_kva, base_price: prix,
      })),
    }],
  }
}

async function monter(enBase = offres) {
  vi.mocked(energyApi.getOffers).mockResolvedValue({ success: true, timestamp, data: enBase })
  const client = createTestQueryClient()
  const { result } = renderHook(function useContribution() {
    const state = useAllOffersState()
    return { state, ai: useAIImport(state), submission: useOfferSubmission(state) }
  }, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  })
  await waitFor(() => expect(result.current.state.filterOfferType).toBe('BASE'))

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

  return { result, importer, envoyer, exporter: result.current.state.buildOfferExportJson }
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, import et export depuis %s', zone => {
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

  it('reconnaît les trois puissances inchangées', async () => {
    const { importer } = await monter()
    const état = await importer(grille('2026-08-01'))
    expect.soft(état.editedOffers).toEqual({})
    expect.soft(état.newPowersData).toEqual([])
    expect(état.unchangedOfferIds).toEqual(new Set(['f3', 'f6', 'f9']))
  })

  it('modifie les prix du 1er août sans clôture ni ajout', async () => {
    const { importer, envoyer } = await monter()
    const état = await importer(grille('2026-08-01', { prix: 0.28 }))
    expect.soft(état.newPowersData).toEqual([])
    for (const id of ['f3', 'f6', 'f9']) {
      expect.soft(état.editedOffers[id]).toMatchObject({ base_price: '0.28' })
      expect.soft(état.editedOffers[id]).not.toHaveProperty('valid_to')
    }

    const contributions = await envoyer()
    expect.soft(contributions.map(c => c.existing_offer_id).sort()).toEqual(['f3', 'f6', 'f9'])
    for (const c of contributions) {
      expect.soft(c.contribution_type).toBe('UPDATE_OFFER')
      expect.soft(c.pricing_data?.base_price).toBe(0.28)
      expect.soft(c.pricing_data).not.toHaveProperty('valid_to')
      const jour = new Date(c.valid_from ?? '').toLocaleDateString('sv-SE', { timeZone: 'Europe/Paris' })
      expect.soft(jour).toBe('2026-08-01')
    }
  })

  it('ajoute seulement la puissance de 12 kVA', async () => {
    const { importer } = await monter()
    const état = await importer(grille('2026-08-01', { variantes: [3, 6, 9, 12] }))
    expect.soft(état.editedOffers).toEqual({})
    expect(état.newPowersData.map(p => p.power)).toEqual([12])
  })

  it('clôt le 14 septembre et importe le 15 depuis un ancien export', async () => {
    const { importer, envoyer } = await monter()
    const état = await importer(grille('2026-09-14T22:00:00+00:00'))
    expect.soft(état.editedOffers).toEqual({
      f3: { valid_to: '2026-09-14' }, f6: { valid_to: '2026-09-14' }, f9: { valid_to: '2026-09-14' },
    })
    expect.soft(état.newPowersData).toMatchObject(puissances.map(power => ({ power, valid_from: '2026-09-15' })))

    const contributions = await envoyer()
    const clôtures = contributions.filter(c => c.contribution_type === 'UPDATE_OFFER')
    const ajouts = contributions.filter(c => c.contribution_type === 'NEW_OFFER')
    expect.soft(clôtures).toMatchObject(['f3', 'f6', 'f9'].map(existing_offer_id => ({
      existing_offer_id, pricing_data: { valid_to: '2026-09-14' },
    })))
    expect(ajouts).toMatchObject(puissances.map(power_kva => ({ power_kva, valid_from: '2026-09-15' })))
  })

  it('importe et envoie les deux jours de la grille historique', async () => {
    const { importer, envoyer } = await monter()
    const état = await importer(grille(début, { valid_until: fin }))
    expect.soft(état.newGroups).toMatchObject([{ validFrom: '2026-08-01', validTo: '2026-08-31' }])
    expect(await envoyer()).toMatchObject(puissances.map(power_kva => ({
      contribution_type: 'NEW_OFFER', power_kva, valid_from: '2026-08-01', pricing_data: { valid_to: '2026-08-31' },
    })))
  })

  it.each([
    { format: 'en jours', de: '2026-08-01', a: '2026-08-31' },
    { format: 'en instants', de: début, a: fin },
  ])('reconnaît la grille historique déjà en base, dates $format', async ({ de, a }) => {
    const { importer } = await monter(offres.map(o => ({ ...o, valid_to: fin })))
    const état = await importer(grille(de, { valid_until: a }))
    expect.soft(état.newGroups).toMatchObject([{ alreadyInDb: true, validFrom: '2026-08-01', validTo: '2026-08-31' }])
    expect(état.totalModificationsCount).toBe(0)
  })

  it.each(['01/08/2026', '2026-02-31', 'YYYY-MM-DD', '2026-09-01xxx', '2026-07-31T22:00:00', 20260801])('refuse la date %j au lieu de la remplacer par le jour courant', async date => {
    const { result } = await monter()
    act(() => result.current.ai.setAiJsonInput(JSON.stringify(grille(date as string))))
    await act(async () => { await result.current.ai.importAIJson() })
    expect(result.current.ai.aiImportResult).toMatchObject({
      success: false, message: expect.stringContaining('"valid_from" illisible'),
    })
    expect(result.current.state.totalModificationsCount).toBe(0)
  })

  it.each([
    { cas: 'une fin avant le début', dates: { valid_from: '2026-09-01', valid_until: '2026-08-31' } },
    { cas: 'une fin sans début', dates: { valid_from: undefined, valid_until: '2026-08-31' } },
  ])('refuse $cas', async ({ dates }) => {
    const { result } = await monter()
    const données = grille('2026-08-01')
    Object.assign(données.offers[0], dates)
    act(() => result.current.ai.setAiJsonInput(JSON.stringify(données)))
    await act(async () => { await result.current.ai.importAIJson() })
    expect(result.current.ai.aiImportResult).toMatchObject({
      success: false, message: expect.stringContaining('"valid_from" doit précéder "valid_until"'),
    })
    expect(result.current.state.totalModificationsCount).toBe(0)
  })

  it('traite une grille close sans « deprecated » comme historique, sans toucher à la grille ouverte', async () => {
    const { importer, envoyer } = await monter()
    const données = grille('2026-03-16', { prix: 0.2, valid_until: '2026-07-31' })
    Object.assign(données.offers[0], { deprecated: false })
    const état = await importer(données)
    expect.soft(état.editedOffers).toEqual({})
    expect(await envoyer()).toMatchObject(puissances.map(power_kva => ({
      contribution_type: 'NEW_OFFER', power_kva, valid_from: '2026-03-16', pricing_data: { valid_to: '2026-07-31' },
    })))
  })

  describe('offres aux noms voisins', () => {
    const plus: EnergyOffer = { ...offres[1], id: 'p6', name: 'Flex Plus', subscription_price: 18 }

    it('réimporte l’export de Flex et Flex Plus sans rien modifier', async () => {
      const { exporter, importer } = await monter([offres[1], plus])
      const état = await importer(exporter([offres[1], plus], 'EDF'))
      expect.soft(état.editedOffers).toEqual({})
      expect(état.unchangedOfferIds).toEqual(new Set(['f6', 'p6']))
    })

    it('ajoute Flex Plus sans écraser Flex, cité dans le même fichier', async () => {
      const { exporter, importer } = await monter([offres[1]])
      const état = await importer(exporter([offres[1], plus], 'EDF'))
      expect.soft(état.editedOffers).toEqual({})
      expect(état.newPowersData).toMatchObject([{ power: 6, offer_name: 'Flex Plus' }])
    })

    it('ne choisit pas entre deux noms approchants', async () => {
      const { importer } = await monter([{ ...offres[1], name: 'Flex Vert' }, plus])
      const état = await importer(grille('2026-08-01', { prix: 0.28, variantes: [6] }))
      expect.soft(état.editedOffers).toEqual({})
      expect(état.newPowersData).toHaveLength(1)
    })

    it('accepte toujours un nom approchant unique', async () => {
      const { importer } = await monter([plus])
      const état = await importer(grille('2026-08-01', { prix: 0.28, variantes: [6] }))
      expect(Object.keys(état.editedOffers)).toEqual(['p6'])
    })
  })

  describe('second import', () => {
    it('retire les prix du premier quand la grille redevient celle de la base', async () => {
      const { importer } = await monter()
      await importer(grille('2026-08-01', { prix: 0.28 }))
      const état = await importer(grille('2026-08-01'))
      expect.soft(état.editedOffers).toEqual({})
      expect(état.totalModificationsCount).toBe(0)
    })

    it('garde un prix corrigé à la main depuis le premier', async () => {
      const { result, importer } = await monter()
      await importer(grille('2026-08-01', { prix: 0.28 }))
      act(() => result.current.state.setEditedOffers(e => ({ ...e, f6: { ...e.f6, base_price: '0.29' } })))
      const état = await importer(grille('2026-08-01'))
      expect(état.editedOffers).toEqual({ f6: { base_price: '0.29' } })
    })
  })

  it('clôt une grille sans date de début sans lui en inventer une', async () => {
    const { importer, envoyer } = await monter([{ ...offres[1], valid_from: undefined }])
    await importer(grille('2026-08-01', { variantes: [6] }))
    const clôture = (await envoyer()).find(c => c.contribution_type === 'UPDATE_OFFER')
    expect.soft(clôture).toMatchObject({ existing_offer_id: 'f6', pricing_data: { valid_to: '2026-07-31' } })
    expect(clôture?.valid_from).toBeUndefined()
  })

  it('réimporte son export sans modification, clôture ni ajout', async () => {
    const { exporter, importer } = await monter()
    const état = await importer(exporter(offres, 'EDF'))
    expect(état.editedOffers).toEqual({})
    expect(état.newPowersData).toEqual([])
    expect(état.newGroups).toEqual([])
    expect(état.totalModificationsCount).toBe(0)
    expect(état.unchangedOfferIds).toEqual(new Set(['f3', 'f6', 'f9']))
  })

  it('exporte le début de la grille ouverte', async () => {
    const { exporter } = await monter()
    expect(exporter(offres, 'EDF').offers).toMatchObject([{ valid_from: '2026-08-01' }])
  })

  it('exporte les deux jours de la grille close', async () => {
    const { exporter } = await monter()
    const historique = exporter([{ ...offres[0], valid_to: fin }], 'EDF')
    expect(historique.offers).toMatchObject([{ valid_from: '2026-08-01', valid_until: '2026-08-31' }])
  })

  it('réunit les puissances closes le même jour à des secondes différentes', async () => {
    const { exporter } = await monter()
    const historique = exporter([
      { ...offres[0], valid_to: fin },
      { ...offres[1], valid_to: '2026-08-31T21:59:00+00:00' },
    ], 'EDF')
    expect(historique.offers).toMatchObject([{ power_variants: [{ power_kva: 3 }, { power_kva: 6 }] }])
  })

  it('date l’extraction du 1er septembre à Paris', async () => {
    const { exporter } = await monter()
    expect(exporter(offres, 'EDF').extraction_date).toBe('2026-09-01')
  })

  it('indique le 1er août dans les offres de l’invite IA', () => {
    const invite = generateAIPrompt('EDF', offres)
    expect(invite).toContain('"valid_from": "2026-08-01"')
  })
})
