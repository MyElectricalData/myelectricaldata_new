import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, within } from '@testing-library/react'
import { energyApi, type ContributionData } from '@/api/energy'
import { toast } from '@/stores/notificationStore'
import { GroupDateEditor, OrphanNewPowers } from '../components/alloffers/OfferGroupCard'
import OfferRow from '../components/alloffers/OfferRow'
import { envoyer, fichier, grille, monter, offre, recap, soumettre } from './contribuer.med337'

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

const b3 = offre('b3', 'BasicWatt', 3)
const c6 = { ...offre('c6', 'Coopérative', 6), subscription_price: 14 }
const catalogue = [b3, offre('b6', 'BasicWatt', 6), offre('b9', 'BasicWatt', 9), c6]
const puissances = [3, 6, 36]
const basic = grille('BasicWatt', puissances, '2026-08-01')

function preparer() {
  return monter(catalogue, state => (
    <>
      <OfferRow state={state} offer={c6} offersInGroup={[c6]} groupName="Coopérative" />
      <GroupDateEditor offersInGroup={[b3]} groupValidFrom={b3.valid_from ?? null} groupValidTo={null}
        editedOffers={state.editedOffers} setEditedOffers={state.setEditedOffers} />
      <section aria-label="Puissances importées"><OrphanNewPowers state={state} /></section>
    </>
  ))
}

async function remplacer(avecPrix = false) {
  const { etat, importer } = await preparer()
  if (avecPrix) fireEvent.change(screen.getByDisplayValue('14'), { target: { value: '17' } })
  await importer(fichier(basic))
  expect(etat().newPowersData.map(p => p.power)).toEqual(puissances)
  for (const id of ['b3', 'b6', 'b9']) expect(etat().editedOffers[id].valid_to).toBe('2026-07-31')
  return etat
}

const ancienne = (nom = 'BasicWatt') => within(recap().getByText(nom).parentElement!)
const nouvelle = () => within(recap().getByText('BasicWatt (BASE)').parentElement!)
const aucun = () => fireEvent.click(nouvelle().getByRole('button', { name: 'Aucun' }))
const toutDecocher = () => fireEvent.click(within(recap().getByText('Tout désélectionner').parentElement!).getByRole('checkbox'))

function casePuissance(section: ReturnType<typeof within>, kva: number) {
  const cellule = section.getByRole('cell', { name: String(kva) })
  return within(cellule.closest('tr')!).getByRole<HTMLInputElement>('checkbox')
}

function supprimer(kva: number) {
  const liste = within(screen.getByRole('region', { name: 'Puissances importées' }))
  const ligne = liste.getByDisplayValue(String(kva)).parentElement!.parentElement!
  fireEvent.click(within(ligne).getByTitle('Supprimer cette puissance'))
}

function verifierPrixSeul(envoi: ContributionData[]) {
  expect(envoi.map(c => c.existing_offer_id ?? c.offer_name)).toEqual(['c6'])
  expect(envoi[0]).toMatchObject({ contribution_type: 'UPDATE_OFFER', pricing_data: { subscription_price: 17 } })
  expect(envoi[0].pricing_data?.valid_to).toBeUndefined()
}

function verifierRemplacement(envoi: ContributionData[], ajouts: number[]) {
  const clotures = envoi.filter(c => c.contribution_type === 'UPDATE_OFFER')
  expect(clotures.map(c => c.existing_offer_id).sort()).toEqual(['b3', 'b6', 'b9'])
  for (const c of clotures) expect(c.pricing_data?.valid_to).toBe('2026-07-31')
  expect(envoi.filter(c => c.contribution_type === 'NEW_OFFER').map(c => [c.power_kva, c.valid_from]))
    .toEqual(ajouts.map(kva => [kva, '2026-08-01']))
}

describe('MED-337, clôture liée à la nouvelle grille', () => {
  it('ne soumet que le prix de Coopérative après « Aucun » sur BasicWatt', async () => {
    await remplacer(true)
    aucun()
    verifierPrixSeul(await envoyer())
  })

  it('décoche les clôtures à la dernière exclusion et les recoche dès le premier ajout', async () => {
    await remplacer()
    const cloturesCochees = () => [3, 6, 9].filter(kva => casePuissance(ancienne(), kva).checked)
    expect(cloturesCochees()).toEqual([3, 6, 9])
    for (const kva of puissances) fireEvent.click(casePuissance(nouvelle(), kva))
    expect.soft(cloturesCochees()).toEqual([])
    fireEvent.click(casePuissance(nouvelle(), 36))
    expect(cloturesCochees()).toEqual([3, 6, 9])
  })

  it.each(['l’en-tête', 'la ligne 6 kVA', '« Tout désélectionner »'])(
    'exclut toute la nouvelle grille depuis %s', async cible => {
      await remplacer(true)
      if (cible === 'l’en-tête') {
        const entete = ancienne().getByRole('columnheader', { name: 'kVA' }).closest('tr')!
        fireEvent.click(within(entete).getByRole('checkbox'))
      } else if (cible === 'la ligne 6 kVA') {
        fireEvent.click(casePuissance(ancienne(), 6))
      } else {
        toutDecocher()
        fireEvent.click(casePuissance(ancienne('Coopérative'), 6))
      }
      expect.soft(puissances.filter(kva => casePuissance(nouvelle(), kva).checked)).toEqual([])
      verifierPrixSeul(await envoyer())
    },
  )

  it('ne soumet que le prix de Coopérative après suppression des trois puissances', async () => {
    await remplacer(true)
    fireEvent.click(recap().getByRole('button', { name: 'Retour' }))
    for (const kva of puissances) supprimer(kva)
    fireEvent.click(screen.getByRole('button', { name: 'Voir le récapitulatif' }))
    verifierPrixSeul(await envoyer())
  })

  it('conserve le remplacement de Coopérative quand seule BasicWatt est exclue', async () => {
    const { importer } = await preparer()
    await importer(fichier(basic, grille('Coopérative', [6], '2026-08-01')))
    aucun()
    expect(await envoyer()).toMatchObject([
      { contribution_type: 'UPDATE_OFFER', existing_offer_id: 'c6', pricing_data: { valid_to: '2026-07-31' } },
      { contribution_type: 'NEW_OFFER', offer_name: expect.stringContaining('Coopérative'), power_kva: 6, valid_from: '2026-08-01' },
    ])
  })

  it('indique que la grille précédente reste en vigueur après exclusion', async () => {
    await remplacer()
    expect(ancienne().getByText(/clôturée au 31\/07\/2026/i)).toBeInTheDocument()
    aucun()
    const section = recap().getByText('BasicWatt').parentElement!
    expect.soft(section).not.toHaveTextContent(/clôturée\s+au/i)
    expect(section).toHaveTextContent(/reste\s+en\s+vigueur/i)
  })

  it('prévient sans envoyer ni perdre les modifications si tout est décoché', async () => {
    const etat = await remplacer(true)
    const { editedOffers, newPowersData } = etat()
    toutDecocher()
    aucun()
    vi.clearAllMocks()
    await soumettre()
    expect.soft(energyApi.submitContributionBatch).not.toHaveBeenCalled()
    const alertes = [toast.warning, toast.info, toast.error].flatMap(fn => vi.mocked(fn).mock.calls)
    expect.soft(alertes, 'Alerte de sélection vide').not.toHaveLength(0)
    expect(etat().submittingOffers, 'Écran de chargement fermé').toBe(false)
    expect(etat().editedOffers).toEqual(editedOffers)
    expect(etat().newPowersData).toEqual(newPowersData)
  })

  it('garde les trois clôtures si seule la nouvelle 6 kVA est décochée', async () => {
    await remplacer()
    fireEvent.click(casePuissance(nouvelle(), 6))
    verifierRemplacement(await envoyer(), [3, 36])
  })

  it('garde les clôtures après suppression de la première puissance', async () => {
    await remplacer()
    fireEvent.click(recap().getByRole('button', { name: 'Retour' }))
    supprimer(3)
    fireEvent.click(screen.getByRole('button', { name: 'Voir le récapitulatif' }))
    verifierRemplacement(await envoyer(), [6, 36])
  })

  it('conserve la fin saisie à la main sur b3 après exclusion', async () => {
    await remplacer()
    fireEvent.click(recap().getByRole('button', { name: 'Retour' }))
    fireEvent.change(screen.getByTitle(/^Date de fin de validité/), { target: { value: '2026-06-30' } })
    fireEvent.click(screen.getByRole('button', { name: 'Voir le récapitulatif' }))
    aucun()
    expect(await envoyer()).toContainEqual(expect.objectContaining({
      contribution_type: 'UPDATE_OFFER', existing_offer_id: 'b3', pricing_data: expect.objectContaining({ valid_to: '2026-06-30' }),
    }))
  })

  it('garde les clôtures si la nouvelle grille existe déjà à 6 kVA et que 9 kVA est exclue', async () => {
    const aout = { ...offre('a6', 'BasicWatt', 6, '2026-08-01'), subscription_price: 26, base_price: 0.28 }
    const { importer, etat } = await monter([...catalogue, aout])
    await importer(fichier(grille('BasicWatt', [6, 9], '2026-08-01')))
    expect(etat().unchangedOfferIds).toContain('a6')
    fireEvent.click(casePuissance(nouvelle(), 9))
    verifierRemplacement(await envoyer(), [])
  })

  // Une entrée par puissance, 6 kVA déjà en base : le lien ne dépend pas de l'ordre du fichier
  it.each([[[6, 9]], [[9, 6]]])('garde les clôtures d’une grille répartie sur les entrées %j', async ordre => {
    const aout = { ...offre('a6', 'BasicWatt', 6, '2026-08-01'), subscription_price: 26, base_price: 0.28 }
    const { importer } = await monter([...catalogue, aout])
    await importer(fichier(...ordre.map(kva => grille('BasicWatt', [kva], '2026-08-01'))))
    fireEvent.click(casePuissance(nouvelle(), 9))
    verifierRemplacement(await envoyer(), [])
  })

  it('retire la clôture avec la dernière puissance sans perdre un prix corrigé sur la même ligne', async () => {
    const etat = await remplacer()
    act(() => etat().updateField('b3', 'subscription_price', '15'))
    for (const index of [2, 1, 0]) act(() => etat().removeNewPower(index))
    expect(etat().editedOffers).toEqual({ b3: { subscription_price: '15' } })
    expect(etat().totalModificationsCount).toBe(1)
  })

  it('oublie la clôture avec la nouvelle grille quand on change de fournisseur', async () => {
    const { etat, importer } = await monter([...catalogue, { ...offre('z6', 'Autre', 6), provider_id: 'p2' }])
    await importer(fichier(basic))
    act(() => etat().setFilterProvider('p2'))
    expect(etat().filterOfferType).toBe('BASE')
    act(() => etat().setFilterProvider('p1'))
    expect(etat().newPowersData).toEqual([])
    expect(etat().editedOffers).toEqual({})
  })

  // Deux débuts dans le même fichier : la clôture, à la veille du plus ancien, ne vaut qu'avec cette grille
  it.each([[['2026-09-01', '2026-08-01']], [['2026-08-01', '2026-09-01']]])(
    'ne lie la clôture qu’à la grille d’août quand le fichier en porte deux, ordre %j', async debuts => {
      const { etat, importer } = await monter(catalogue)
      await importer(fichier(...debuts.map(d => grille('BasicWatt', [d === '2026-08-01' ? 6 : 9], d))))
      for (const id of ['b3', 'b6', 'b9']) expect.soft(etat().editedOffers[id].valid_to).toBe('2026-07-31')
      const aout = within(recap().getByText(/^Valide depuis août/).closest('div')!.parentElement!)
      fireEvent.click(casePuissance(aout, 6))
      expect((await envoyer()).map(c => [c.contribution_type, c.power_kva, c.valid_from]))
        .toEqual([['NEW_OFFER', 9, '2026-09-01']])
    },
  )

  it('n’envoie ni grille historique ni nouvelle offre après « Tout désélectionner »', async () => {
    const { importer } = await preparer()
    await importer(fichier(basic, grille('Coopérative', [6], '2025-08-01', '2026-02-04'), grille('Neuve', [6], '2026-08-01')))
    toutDecocher()
    expect.soft(recap().getAllByRole('checkbox').filter(c => (c as HTMLInputElement).checked)).toEqual([])
    vi.clearAllMocks()
    await soumettre()
    expect(energyApi.submitContributionBatch).not.toHaveBeenCalled()
  })
})
