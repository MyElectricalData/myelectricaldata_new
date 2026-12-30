import { expect, it } from 'vitest'
import { renderHook, screen } from '@testing-library/react'
import type { EnergyOffer } from '@/api/energy'
import {
  type Compteur, nuit, offresCompteur, offresIndependantes, simuler, zen,
} from '@/test/simulatorPage'
import { useConsumptionEuroCalcs } from '../ConsumptionEuro/hooks/useConsumptionEuroCalcs'

const demiHeure = { ranges: ['22:30-06:30'] }
const deuxPlages = { ranges: ['HC (2H30-6H30;13H00-15H00)'] }
const saisons = {
  ...nuit,
  seasons: { since: '2026-01-01', winter: ['22:30-06:30'], summer: ['23:30-07:30'] },
}
const troisJours = { ...nuit, full_offpeak_weekdays: [2, 5, 6] }
const mercrediSeul = { ranges: [], full_offpeak_weekdays: [2] }

type Page = Awaited<ReturnType<typeof simuler>>

function coutAffiche(page: Page, offre: EnergyOffer) {
  const total = page.deplier(offre).getByText('Total énergie').nextElementSibling?.textContent ?? ''
  expect(total, offre.name).toMatch(/^\d+\.\d{2} €$/)
  return parseFloat(total)
}

const cas: [30 | 60, string, Compteur][] = [
  [30, '22 h à 6 h', nuit],
  [30, '22 h 30 à 6 h 30', demiHeure],
  [30, '23 h 32 à 7 h 32', { ranges: ['23:32-07:32'] }],
  [30, 'deux plages dans deux chaînes', { ranges: ['02:00-06:00', '13:00-15:00'] }],
  [30, 'deux plages dans une chaîne', deuxPlages],
  [30, 'deux plages à l’heure pile dans une chaîne', { ranges: ['HC (2H00-6H00;13H00-15H00)'] }],
  [30, 'plages saisonnières', saisons],
  [30, '22 h à 6 h et mercredi', { ...nuit, full_offpeak_weekdays: [2] }],
  [30, '22 h à 6 h et mercredi, samedi, dimanche', troisJours],
  [30, 'plages saisonnières et mercredi', { ...saisons, full_offpeak_weekdays: [2] }],
  [30, 'mercredi seul sans plage', mercrediSeul],
  [30, 'aucun réglage, repli 22 h à 6 h', null],
  [60, '22 h 30 à 6 h 30', demiHeure],
  [60, 'deux plages dans une chaîne', deuxPlages],
  [60, 'mercredi seul sans plage', mercrediSeul],
]

it.each(cas)('%i min, %s, même coût que la page Euro', async (pas, _, compteur) => {
  const page = await simuler(compteur, offresCompteur, pas)
  const debut = pas === 30 ? '16 mars' : '16 février'
  expect(screen.getByText(/^votre consommation réelle du/)).toHaveTextContent(`${debut} 2026 au 19 avril 2026`)
  expect(screen.getByText(/^Seuls \d+ jours sur/)).toHaveTextContent(`Seuls ${page.jours} jours sur`)
  const total = screen.getByText(/Consommation totale sur la période/).querySelector('strong')

  for (const offre of offresCompteur) {
    const { result, unmount } = renderHook(() => useConsumptionEuroCalcs({
      selectedPDL: page.pdl.usage_point_id, selectedPDLDetails: page.pdl, selectedOffer: offre, hcHpCalculationTrigger: 0,
    }), { wrapper: page.wrapper })
    expect(result.current.yearlyCosts).toHaveLength(1)
    const [euro] = result.current.yearlyCosts
    expect(euro.days).toBe(page.jours)
    expect(total?.textContent).toBe(`${euro.totalKwh.toFixed(2)} kWh`)
    unmount()

    const obtenu = coutAffiche(page, offre)
    const attendu = euro.consumptionCost
    const message = `${offre.offer_type}, attendu ${attendu.toFixed(2)} €, obtenu ${obtenu.toFixed(2)} €`
    expect.soft(Math.abs(obtenu - attendu), message).toBeLessThanOrEqual(0.01)
  }
})

// Montants affichés figés avant le correctif, dans l’ordre des quatre offres.
it.each([
  [30, [524.38, 539.53, 422.07, 431.38]],
  [60, [943.65, 1068.44, 766.92, 776.29]],
] as const)('témoin à %i min, 22 h à 6 h sans jour coché', async (pas, montants) => {
  const page = await simuler(nuit, offresCompteur, pas)
  expect(offresCompteur.map(offre => coutAffiche(page, offre))).toEqual(montants)
})

async function couts(compteur: Compteur, offres: EnergyOffer[], ...reste: [pas?: 30 | 60, options?: Parameters<typeof simuler>[3]]) {
  const page = await simuler(compteur, offres, ...reste)
  const montants = offres.map(offre => coutAffiche(page, offre))
  page.unmount()
  return montants
}

it('les sept offres indépendantes du compteur gardent un coût positif identique', async () => {
  const reference = await couts(nuit, offresIndependantes)
  for (const montant of reference) expect(montant).toBeGreaterThan(0)
  for (const compteur of [demiHeure, troisJours, mercrediSeul]) {
    expect(await couts(compteur, offresIndependantes)).toEqual(reference)
  }
})

it('Zen Week-End Plus ne compte pas deux fois le samedi et le dimanche cochés', async () => {
  const reference = await couts(nuit, [zen])
  expect(reference[0]).toBeGreaterThan(0)
  expect(await couts({ ...nuit, full_offpeak_weekdays: [5, 6] }, [zen])).toEqual(reference)
})

it('attend la configuration du compteur avant le lancement automatique', async () => {
  const reference = await couts(demiHeure, offresCompteur)
  expect(await couts(demiHeure, offresCompteur, 30, { compteurEnRetard: true })).toEqual(reference)
})

it('garde le pas porté par la mesure seule', async () => {
  const reference = await couts(demiHeure, offresCompteur, 60)
  expect(await couts(demiHeure, offresCompteur, 60, { pasGlobal: true })).toEqual(reference)
})
