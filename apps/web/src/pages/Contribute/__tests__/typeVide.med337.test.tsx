import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen } from '@testing-library/react'
import OfferTypeSelector from '../components/alloffers/OfferTypeSelector'
import OfferGroupCard from '../components/alloffers/OfferGroupCard'
import NewGroupForm, { AddNewGroupButton } from '../components/alloffers/NewGroupForm'
import { envoyer, monter, offre, recap } from './contribuer.med337'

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

const groupeIntact = [expect.objectContaining({
  name: '', validFrom: '2026-09-01', powers: [{ power: 0, fields: {} }],
})]
const choisir = (type: string) => fireEvent.click(screen.getByText(type))
const confirmation = () => screen.queryByRole('heading', { name: 'Modifications non soumises' })

function confirmer() {
  expect(confirmation()).not.toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Continuer sans soumettre' }))
}

async function editer() {
  const { etat } = await monter([offre('b6', 'BasicWatt', 6)], state => (
    <>
      <OfferTypeSelector state={state} />
      {state.visibleGroupNames.map(nom => <OfferGroupCard key={nom} state={state} groupName={nom} />)}
      {state.newGroups.map((_, i) => <NewGroupForm key={i} state={state} groupIndex={i} />)}
      <AddNewGroupButton state={state} />
    </>
  ))
  return etat
}

const modifierPrix = () => fireEvent.change(screen.getByDisplayValue('16'), { target: { value: '18' } })
const ajouterGroupe = () => fireEvent.click(screen.getByRole('button', { name: /Créer un nouveau groupe/ }))
const saisir = (champ: RegExp, value: string) => fireEvent.change(screen.getByPlaceholderText(champ), { target: { value } })

describe('MED-337, choix d’un type vide en édition', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-08-31T22:30:00Z'))
  })

  afterEach(() => vi.useRealTimers())

  it('initialise un seul groupe Tempo au premier septembre à Paris', async () => {
    const etat = await editer()
    choisir('Tempo')
    expect(etat().filterOfferType).toBe('TEMPO')
    expect(etat().newGroups).toEqual(groupeIntact)
  })

  it('passe de Tempo à EJP puis Base sans confirmation ni modification pour un groupe intact', async () => {
    const etat = await editer()
    choisir('Tempo')
    expect.soft(etat().newGroups).toEqual(groupeIntact)
    expect.soft(etat().totalModificationsCount).toBe(0)
    choisir('EJP')
    expect(confirmation()).toBeNull()
    expect(etat().filterOfferType).toBe('EJP')
    expect.soft(etat().newGroups).toEqual(groupeIntact)
    expect.soft(etat().totalModificationsCount).toBe(0)
    choisir('Base')
    expect(confirmation()).toBeNull()
    expect(etat().filterOfferType).toBe('BASE')
    expect(etat().newGroups).toEqual([])
  })

  it('ne compte pas comme modification un groupe ajouté au bouton et laissé intact', async () => {
    const etat = await editer()
    ajouterGroupe()
    expect(etat().newGroups).toEqual(groupeIntact)
    expect.soft(etat().totalModificationsCount).toBe(0)
    choisir('Tempo')
    expect(confirmation()).toBeNull()
  })

  it('abandonne le prix modifié et crée le groupe Tempo après confirmation', async () => {
    const etat = await editer()
    modifierPrix()
    choisir('Tempo')
    expect(etat().filterOfferType).toBe('BASE')
    confirmer()
    expect(etat().editedOffers).toEqual({})
    expect(etat().filterOfferType).toBe('TEMPO')
    expect(etat().newGroups).toEqual(groupeIntact)
  })

  it('remplace le groupe renseigné par un seul groupe intact après confirmation', async () => {
    const etat = await editer()
    ajouterGroupe()
    saisir(/Nom de l'offre \(ex/, 'Soleil')
    saisir(/^0\.00$/, '21')
    expect(etat().newGroups).toMatchObject([{ name: 'Soleil', powers: [{ fields: { subscription_price: '21' } }] }])
    choisir('EJP')
    confirmer()
    expect(etat().filterOfferType).toBe('EJP')
    expect(etat().newGroups).toEqual(groupeIntact)
  })

  it.each([
    ['du nom', /Nom de l'offre \(ex/, 'Soleil'],
    ['de la puissance', /^kVA$/, '9'],
    ['du prix', /^0\.00$/, '21'],
  ] as const)('compte la saisie isolée %s comme modification et demande confirmation', async (_, champ, valeur) => {
    const etat = await editer()
    ajouterGroupe()
    saisir(champ, valeur)
    expect(etat().totalModificationsCount).toBe(1)
    choisir('Tempo')
    expect(confirmation()).not.toBeNull()
    expect(etat().filterOfferType).toBe('BASE')
  })

  it('conserve le type et le prix modifié en cas d’annulation', async () => {
    const etat = await editer()
    modifierPrix()
    choisir('Tempo')
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(confirmation()).toBeNull()
    expect(etat().filterOfferType).toBe('BASE')
    expect(etat().editedOffers).toMatchObject({ b6: { subscription_price: '18' } })
    expect(etat().totalModificationsCount).toBe(1)
  })

  it('ne crée aucun groupe en revenant au type Base déjà pourvu', async () => {
    const etat = await editer()
    choisir('Tempo')
    expect(etat().filterOfferType).toBe('TEMPO')
    choisir('Base')
    expect(etat().filterOfferType).toBe('BASE')
    expect(etat().newGroups).toEqual([])
  })

  it('laisse soumettre une autre modification sans remplir le groupe intact', async () => {
    const etat = await editer()
    choisir('Tempo')
    act(() => etat().setProvidersToRemove(['p1']))
    act(() => etat().openRecapModal())
    expect.soft(recap().queryByText('Sans nom')).toBeNull()
    expect((await envoyer()).map(c => c.offer_name)).toEqual(['[SUPPRESSION FOURNISSEUR] Enercoop'])
  })

  it('bloque la soumission d’un groupe commencé mais incomplet', async () => {
    const etat = await editer()
    choisir('Tempo')
    saisir(/Nom de l'offre \(ex/, 'Soleil')
    act(() => etat().setPriceSheetUrl('https://example.org/grille.pdf'))
    act(() => etat().openRecapModal())
    expect(recap().getByText('Soleil')).toBeInTheDocument()
    expect(recap().getByRole('button', { name: 'Soumettre' })).toBeDisabled()
  })

  it('recrée le groupe au clic sur le type vide déjà choisi, sans toucher à un groupe commencé', async () => {
    const etat = await editer()
    choisir('Tempo')
    act(() => etat().setNewGroups([]))
    choisir('Tempo')
    expect(etat().newGroups).toEqual(groupeIntact)
    saisir(/Nom de l'offre \(ex/, 'Soleil')
    choisir('Tempo')
    expect(etat().newGroups).toMatchObject([{ name: 'Soleil' }])
  })
})
