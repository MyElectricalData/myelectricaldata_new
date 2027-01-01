import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, within } from '@testing-library/react'
import { toast } from '@/stores/notificationStore'
import { envoyer, fichier, grille, monter, offre, recap } from './contribuer.med337'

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

// Une autre offre BASE permet de charger le fournisseur sans chevauchement avec BasicWatt.
const cooperative = offre('c6', 'Coopérative', 6)
const ouverte = grille('BasicWatt', [6, 9], '2026-08-01')
const close = grille('BasicWatt', [6], '2026-02-05', '2026-07-31')
const enBase = { ...offre('b6', 'BasicWatt', 6), ...close.power_variants[0], valid_to: '2026-07-31' }
const periode = /05 févr\.? 2026\s*→\s*31 juil\.? 2026/i
const suppression = { offer_name: 'Coopérative', offer_type: 'BASE', deprecated: true }

async function importer(...offres: object[]) {
  const page = await monter([cooperative])
  return page.importer(fichier(...offres))
}

async function ajouts() {
  const envoi = await envoyer()
  for (const c of envoi) {
    expect(c.contribution_type).toBe('NEW_OFFER')
    expect(c.offer_name).toContain('BasicWatt')
  }
  return envoi.map(c => [c.valid_from, c.pricing_data?.valid_to, c.power_kva]).sort()
}

function detail(nom: string) {
  const panneau = within(screen.getByRole('region', { name: 'Import' }))
  return panneau.getByText(nom).closest('li')!
}

describe('MED-337, périodes des grilles importées', () => {
  it('récapitule et envoie la grille close à 6 kVA avec la grille ouverte', async () => {
    await importer(ouverte, close)
    expect.soft(recap().queryByText(periode)).not.toBeNull()
    expect(await ajouts()).toEqual([
      ['2026-02-05', '2026-07-31', 6],
      ['2026-08-01', undefined, 6],
      ['2026-08-01', undefined, 9],
    ])
  })

  it('garde la puissance commune à deux périodes historiques distinctes', async () => {
    await importer(grille('BasicWatt', [6, 9], '2025-08-01', '2026-02-04'), close)
    expect(await ajouts()).toEqual([
      ['2025-08-01', '2026-02-04', 6],
      ['2025-08-01', '2026-02-04', 9],
      ['2026-02-05', '2026-07-31', 6],
    ])
  })

  it('reconnaît la grille close déjà en base au réimport de l’export du site', async () => {
    const catalogue = [offre('a6', 'BasicWatt', 6, '2026-08-01'), offre('a9', 'BasicWatt', 9, '2026-08-01'), enBase]
    const { etat, importer } = await monter(catalogue)
    const donnees = etat().buildOfferExportJson(catalogue, 'Enercoop')
    expect(donnees.offers).toHaveLength(2)
    expect(donnees.offers).toContainEqual(expect.objectContaining(close))
    await importer(donnees)
    expect(etat().unchangedOfferIds).toEqual(new Set(['a6', 'a9']))
    expect(etat().totalModificationsCount).toBe(0)
    expect(etat().newGroups).toMatchObject([{
      name: 'BasicWatt', validFrom: '2026-02-05', validTo: '2026-07-31', alreadyInDb: true, powers: [{ power: 6 }],
    }])
  })

  it('annonce une grille historique inchangée sans suppression ni fausse absence de correspondance', async () => {
    const { importer } = await monter([cooperative, enBase])
    const { message } = await importer(fichier(close))
    expect(message).toMatch(/1 inchangée/i)
    expect.soft(message).not.toMatch(/supprim|suppression/i)
    expect(detail('BasicWatt')).not.toHaveTextContent(/suppression proposée|aucune correspondance/i)
  })

  it('annonce une nouvelle grille historique sans proposer de suppression', async () => {
    const { message } = await importer(close)
    expect.soft(message).not.toMatch(/supprim|suppression/i)
    expect(detail('BasicWatt')).not.toHaveTextContent(/suppression proposée/i)
  })

  it('n’annonce aucune suppression sans offre du type visé', async () => {
    const { message } = await importer({ ...suppression, offer_type: 'EJP' })
    expect(message).not.toMatch(/offre.*à supprimer/i)
  })

  it.each([
    ['avec le même début', '2026-08-01'],
    ['sans début', undefined],
  ])('déduplique la ligne ouverte à 6 kVA %s', async (_, debut) => {
    await importer(ouverte, grille('BasicWatt', [6], debut))
    expect(await ajouts()).toEqual([['2026-08-01', undefined, 6], ['2026-08-01', undefined, 9]])
  })

  it('déduplique le 6 kVA historique déjà porté par la même période, écrite en jour ou en instant UTC', async () => {
    await importer(grille('BasicWatt', [6, 9], '2026-02-05', '2026-07-31'),
      { ...close, valid_from: '2026-02-04T23:00:00Z' })
    expect(await ajouts()).toEqual([['2026-02-05', '2026-07-31', 6], ['2026-02-05', '2026-07-31', 9]])
  })

  it('propose la suppression de l’unique offre visée sans prix', async () => {
    const { message } = await importer(suppression)
    expect(message).toContain('1 offre(s) à supprimer')
    expect(detail('Coopérative')).toHaveTextContent(/suppression proposée/i)
  })

  it('écarte, en le disant, une grille obsolète sans date de fin au lieu de l’envoyer comme ouverte', async () => {
    await importer(ouverte, { ...grille('BasicWatt', [6], '2026-02-05'), deprecated: true })
    expect.soft(toast.warning).toHaveBeenCalledWith(expect.stringMatching(/BasicWatt.*valid_until/))
    expect(await ajouts()).toEqual([['2026-08-01', undefined, 6], ['2026-08-01', undefined, 9]])
  })

  it('garde sans date de fin une offre fermée à la vente, seule grille de ce nom dans le fichier', async () => {
    await importer({ ...close, valid_until: undefined, deprecated: true })
    expect(toast.warning).not.toHaveBeenCalled()
    expect(await ajouts()).toEqual([['2026-02-05', undefined, 6]])
  })

  it('ne recoche pas un doublon de la base avec « Tout sélectionner »', async () => {
    const { importer } = await monter([cooperative, { ...enBase, subscription_price: 99 }])
    await importer(fichier(grille('BasicWatt', [6, 9], '2026-02-05', '2026-07-31')))
    const globale = () => within(recap().getByText(/^Tout (dé)?sélectionner$/).parentElement!).getByRole('checkbox')
    fireEvent.click(globale())
    fireEvent.click(globale())
    expect(await ajouts()).toEqual([['2026-02-05', '2026-07-31', 9]])
  })
})
