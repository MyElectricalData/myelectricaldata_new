import { describe, expect, it } from 'vitest'
import { meterOffpeakShare } from '../simulatorOffpeak'
import { computeSeasonalCost, isEnercoopTwoSeasonsOffer, peakDayLabel, type SeasonalContext } from '../simulatorSeasonal'

const deuxSaisons = {
  offer_type: 'SEASONAL', name: 'FlexiWatt 2 saisons',
  hc_price_winter: 0.22356, hp_price_winter: 0.31601,
  hc_price_summer: 0.13831, hp_price_summer: 0.19567,
}
const pointeMobile = {
  offer_type: 'SEASONAL', name: 'FlexiWatt 2 saisons + Pointe Mobile',
  hc_price_winter: 0.21613, hp_price_winter: 0.29011,
  hc_price_summer: 0.13764, hp_price_summer: 0.19576, peak_day_price: 0.53744,
}
const compteur = meterOffpeakShare({ ranges: ['22:00-06:00'] })

function contexte(providerName: SeasonalContext['providerName'], rouges: string[] = []): SeasonalContext {
  const joursRouges = new Set(rouges)
  return { providerName, offpeakShareOf: compteur, colorOf: jour => joursRouges.has(jour) ? 'RED' : 'BLUE' }
}

function jours(debut: string, fin: string) {
  const resultat: string[] = []
  const date = new Date(debut + 'T00:00:00Z')
  for (let jour = debut; jour <= fin; jour = date.toISOString().slice(0, 10)) {
    resultat.push(jour)
    date.setUTCDate(date.getUTCDate() + 1)
  }
  return resultat
}

function enSemaine(jour: string) {
  const indice = new Date(jour + 'T00:00:00Z').getUTCDay()
  return indice >= 1 && indice <= 5
}

function journee(dateOnly: string) {
  return Array.from({ length: 24 }, (_, hour) => ({
    date: `${dateOnly} ${String(hour).padStart(2, '0')}:00:00`, dateOnly, hour, minute: 0, durationMinutes: 60, value: 1000,
  }))
}

const enercoop = contexte('Enercoop')
const rougesJanvier = jours('2025-01-02', '2025-01-29').filter(enSemaine)

describe('Autres offres inchangées', () => {
  it.each([
    ['Octopus Energy', 'Octopus Eco Fixe'], ['LLUM', 'LLUM'], ['Alterna', 'Alterna'], ['EDF', 'CU4'], ['EDF', 'MU4'],
  ])('%s, %s suit les plages du compteur en semaine, le week-end et les jours fériés', (fournisseur, name) => {
    for (const [jour, hiver] of [
      ['2025-01-14', true], ['2025-01-18', true], ['2025-01-01', true],
      ['2025-07-15', false], ['2025-07-20', false], ['2025-05-01', false],
    ] as const) {
      for (const point of journee(jour)) {
        const hc = point.hour < 6 || point.hour >= 22
        const cout = computeSeasonalCost([point], { ...deuxSaisons, name }, contexte(fournisseur))
        expect(cout, point.date).toMatchObject({
          hcWinterKwh: Number(hiver && hc), hpWinterKwh: Number(hiver && !hc),
          hcSummerKwh: Number(!hiver && hc), hpSummerKwh: Number(!hiver && !hc),
        })
      }
    }
  })

  it('applique les plages saisonnières du compteur à partir du jour de prise d’effet', () => {
    const config = {
      ranges: ['22:00-06:00'],
      seasons: { since: '2025-03-31', winter: ['13:00-15:00'], summer: ['10:00-14:00'] },
    }
    const ctx = { ...contexte('EDF'), offpeakShareOf: meterOffpeakShare(config) }
    const points = jours('2025-03-30', '2025-04-01').flatMap(journee)
    expect(computeSeasonalCost(points, { ...deuxSaisons, name: 'MU4' }, ctx)).toMatchObject({
      hcWinterKwh: 10, hpWinterKwh: 38, hcSummerKwh: 4, hpSummerKwh: 20,
    })
  })

  it('facture 20 jours rouges entiers au prix de pointe, heures creuses comprises', () => {
    const offre = { ...pointeMobile, name: 'Offre saisonnière à pointe' }
    const cout = computeSeasonalCost(rougesJanvier.flatMap(journee), offre, contexte('Alterna', rougesJanvier))
    expect(cout).toMatchObject({ peakDayKwh: 480, hcWinterKwh: 0, hpWinterKwh: 0 })
    expect(cout.energyCost).toBeCloseTo(480 * offre.peak_day_price, 3)
  })
})

describe('Règles des offres saisonnières Enercoop', () => {
  it.each([
    ['Enercoop', deuxSaisons.name], ['Enercoop', pointeMobile.name], ['Enercoop', 'FlexiWatt 2 saisons - 6 kVA'],
    ['Enercoop', 'Flexibilité 2 saisons'], [undefined, deuxSaisons.name], [undefined, 'Flexi WATT - 2 saisons'],
    [undefined, 'FLEXI WATT 2 SAISON'],
  ] as const)('reconnaît le fournisseur %s et le libellé « %s »', (fournisseur, name) => {
    expect(computeSeasonalCost(journee('2025-01-14'), { ...deuxSaisons, name }, contexte(fournisseur)))
      .toMatchObject({ hcWinterKwh: 10, hpWinterKwh: 14 })
  })

  it.each([
    ['2025-01-14', 'hcWinterKwh', 'hpWinterKwh', [0, 1, 2, 3, 4, 5, 6, 13, 14, 15]],
    ['2025-07-15', 'hcSummerKwh', 'hpSummerKwh', [11, 12, 13, 14, 15, 16]],
  ] as const)('classe chaque heure du %s selon la grille de l’offre', (jour, hc, hp, heures) => {
    const creuses = new Set<number>(heures)
    for (const point of journee(jour)) {
      const cout = computeSeasonalCost([point], deuxSaisons, enercoop)
      expect.soft([cout[hc], cout[hp]], point.date).toEqual(creuses.has(point.hour) ? [1, 0] : [0, 1])
    }
  })

  it.each([
    ['2025-03-31', 10, 14, 0, 0], ['2025-04-01', 0, 0, 6, 18],
    ['2025-10-31', 0, 0, 6, 18], ['2025-11-03', 10, 14, 0, 0],
  ] as const)('applique la saison du %s', (jour, hcWinterKwh, hpWinterKwh, hcSummerKwh, hpSummerKwh) => {
    expect(computeSeasonalCost(journee(jour), deuxSaisons, enercoop))
      .toMatchObject({ hcWinterKwh, hpWinterKwh, hcSummerKwh, hpSummerKwh })
  })

  it.each([
    ['week-end', 'hcWinterKwh', ['2025-01-18', '2025-01-19']],
    ['week-end', 'hcSummerKwh', ['2025-07-19', '2025-07-20']],
    ['férié', 'hcWinterKwh', ['2025-01-01', '2025-11-11', '2025-12-25', '2027-11-01']],
    ['férié', 'hcSummerKwh', [
      '2025-04-21', '2025-05-01', '2025-05-08', '2025-05-29', '2025-06-09', '2025-07-14', '2025-08-15',
      '2024-04-01', '2024-05-09', '2024-05-20', '2026-04-06', '2026-05-14', '2026-05-25',
    ]],
  ] as const)('classe chaque jour de type %s entièrement en %s', (_, hc, dates) => {
    for (const jour of dates) {
      expect.soft(computeSeasonalCost(journee(jour), deuxSaisons, enercoop)[hc], jour).toBe(24)
    }
  })

  it.each(['2025-12-24', '2025-12-31'])('conserve la grille ordinaire le %s', jour => {
    expect(computeSeasonalCost(journee(jour), deuxSaisons, enercoop)).toMatchObject({ hcWinterKwh: 10, hpWinterKwh: 14 })
  })

  it('facture uniquement les heures pleines du mardi rouge en Pointe Mobile', () => {
    const jour = '2025-01-14'
    const cout = computeSeasonalCost(journee(jour), pointeMobile, contexte('Enercoop', [jour]))
    expect.soft(cout).toMatchObject({ peakDayKwh: 14, hcWinterKwh: 10, hpWinterKwh: 0 })
    expect(cout.energyCost).toBeCloseTo(10 * 0.21613 + 14 * 0.53744, 3)
  })

  it('revient au tarif normal le seizième jour rouge de la même saison', () => {
    const rouges = [...jours('2024-12-02', '2024-12-20').filter(enSemaine), '2025-01-02']
    // Le dernier jour ne contient qu'un relevé à 9 h, pour identifier le jour exclu du quota.
    const points = [...rouges.slice(0, 15).flatMap(journee), journee('2025-01-02')[9]]
    expect(computeSeasonalCost(points, pointeMobile, contexte('Enercoop', rouges)))
      .toMatchObject({ peakDayKwh: 210, hcWinterKwh: 150, hpWinterKwh: 1 })
  })

  it('compte les jours rouges de la saison antérieurs à la période et les jours sans relevé', () => {
    const rouges = [...jours('2024-12-02', '2024-12-20').filter(enSemaine).slice(0, 14), '2025-01-14', '2025-01-15']
    const ctx = { ...contexte('Enercoop', rouges), calendarDays: jours('2024-11-01', '2025-01-31') }
    const cout = computeSeasonalCost(jours('2025-01-01', '2025-01-31').flatMap(journee), pointeMobile, ctx)
    // 14 jours de pointe en décembre : il n'en reste qu'un, le 14 janvier
    expect(cout).toMatchObject({ peakDayKwh: 14, enercoopPeakDays: 1 })
  })

  it.each(['chronologique', 'inversé'])('retient les quinze premiers jours de chacune des deux saisons, ordre %s', ordre => {
    const rouges = [...rougesJanvier, ...jours('2026-01-02', '2026-01-29').filter(enSemaine)]
    const points = [
      ...jours('2024-11-01', '2025-03-31'), ...jours('2025-11-01', '2026-03-31'),
    ].flatMap(journee)
    // Seules les cinq dernières journées rouges de chaque saison ont un relevé de pointe manquant.
    const tardifs = new Set([...rouges.slice(15, 20), ...rouges.slice(35)])
    const releves = points.filter(point => point.hour !== 9 || !tardifs.has(point.dateOnly))
    const cout = computeSeasonalCost(ordre === 'inversé' ? releves.reverse() : releves, pointeMobile, contexte('Enercoop', rouges))
    expect(cout.peakDayKwh).toBe(30 * 14)
  })

  it('conserve le tarif ordinaire sans prix de pointe un jour rouge', () => {
    const points = journee('2025-01-14')
    expect(computeSeasonalCost(points, deuxSaisons, contexte('Enercoop', ['2025-01-14'])))
      .toEqual(computeSeasonalCost(points, deuxSaisons, enercoop))
  })

  it.each([
    { offre: deuxSaisons, hpWinterKwh: 1456, peakDayKwh: 0, euros: 1806.9234 },
    { offre: pointeMobile, hpWinterKwh: 1246, peakDayKwh: 210, euros: 1803.6139 },
  ] as const)('retrouve le bilan annuel de $offre.name en 2025', ({ offre, hpWinterKwh, peakDayKwh, euros }) => {
    const points = jours('2025-01-01', '2025-12-31').flatMap(journee)
    expect(points).toHaveLength(8760)
    const cout = computeSeasonalCost(points, offre, contexte('Enercoop', rougesJanvier))
    expect.soft(cout).toMatchObject({ hcWinterKwh: 2168, hpWinterKwh, hcSummerKwh: 2490, hpSummerKwh: 2646, peakDayKwh })
    expect(cout.energyCost).toBeCloseTo(euros, 3)
  })
})

describe('Libellés et périmètre des offres Enercoop', () => {
  it('annonce les heures pleines et le nombre de jours retenus pour Enercoop seulement', () => {
    const points = rougesJanvier.flatMap(journee)
    expect(peakDayLabel(computeSeasonalCost(points, pointeMobile, contexte('Enercoop', rougesJanvier))))
      .toBe('Jours de pointe, heures pleines (15 j)')
    const autre = { ...pointeMobile, name: 'Offre saisonnière à pointe' }
    expect(peakDayLabel(computeSeasonalCost(points, autre, contexte('Alterna', rougesJanvier)))).toBe('Jours de pointe')
    expect(peakDayLabel(undefined)).toBe('Jours de pointe')
  })

  it.each([
    ['EDF', 'SEASONAL', 'Zen Week-End Option Flex'], ['Enercoop', 'HC_NUIT_WEEKEND', 'FlexiWatt Nuit & Week-end'],
    ['Octopus Energy', 'SEASONAL', 'Eco Fixe HPHC'],
    // Offre fermée distincte : l'annexe d'Enercoop ne lui applique pas la grille FlexiWatt
    ['Enercoop', 'SEASONAL', '2 saisons HP/HC'], ['Enercoop', 'SEASONAL', '2 saisons HP / HC - 6 kVA'],
  ])('écarte %s %s « %s »', (fournisseur, offer_type, name) => {
    expect(isEnercoopTwoSeasonsOffer({ offer_type, name }, fournisseur)).toBe(false)
  })
})
