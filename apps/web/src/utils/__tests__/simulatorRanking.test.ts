import { describe, it, expect } from 'vitest'
import { offerUncoloredDays, partitionSimulationResults, rankingSummary } from '../simulatorRanking'

describe('Classement des offres chiffrables', () => {
  const tempo = { offerName: 'Tempo', totalCost: 50, uncoloredDays: 1 }
  const base = { offerName: 'Base', totalCost: 120 }
  const heuresCreuses = { offerName: 'Heures creuses', totalCost: 105, uncoloredDays: 0 }

  it('écarte Tempo de la meilleure offre du PDF dès un jour sans couleur malgré son coût inférieur', () => {
    const { ranked, unpriceable } = partitionSimulationResults([tempo, base, heuresCreuses])
    expect(ranked).toEqual([heuresCreuses, base])
    expect(unpriceable).toEqual([tempo])
  })

  it('classe par coût croissant les offres dont le nombre de jours sans couleur est nul ou absent', () => {
    expect(partitionSimulationResults([base, heuresCreuses])).toEqual({
      ranked: [heuresCreuses, base],
      unpriceable: [],
    })
  })

  it('laisse le classement vide et trie les offres non chiffrables par nom en français', () => {
    const eclair = { offerName: 'Éclair', totalCost: 150, uncoloredDays: 3 }
    expect(partitionSimulationResults([tempo, eclair])).toEqual({
      ranked: [],
      unpriceable: [eclair, tempo],
    })
  })

  it('préserve les valeurs et l’ordre du tableau fourni', () => {
    const results = [base, tempo, heuresCreuses]
    const before = results.map(result => ({ ...result }))
    partitionSimulationResults(results)
    expect(results).toEqual(before)
  })
})

describe('Synthèse du classement', () => {
  it('renvoie null sans offre classée', () => {
    expect(rankingSummary([])).toBeNull()
  })

  it('retient la première et la dernière offre et calcule leur écart de coût', () => {
    const best = { offerName: 'Base', totalCost: 125.25 }
    const middle = { offerName: 'Tempo', totalCost: 135 }
    const worst = { offerName: 'Heures creuses', totalCost: 180.75 }
    expect(rankingSummary([best, middle, worst])).toEqual({ best, worst, savings: 55.5 })
  })
})

describe('Jours sans couleur qui comptent pour une offre', () => {
  const counts = { tempo: 7, season: 3, ejp: 2 }

  it('compte tous les jours sans couleur pour une offre Tempo', () => {
    expect(offerUncoloredDays({ offerType: 'TEMPO' }, counts)).toBe(7)
  })

  it('compte les jours absents du calendrier EJP, pas ceux sans couleur Tempo, pour une offre EJP chiffrée', () => {
    expect(offerUncoloredDays({ offerType: 'EJP', ejp_normal: 0.15, ejp_peak: 0.9 }, counts)).toBe(2)
  })

  it('compte les jours de saison pour une offre saisonnière à prix de jour de pointe (proxy rouge Tempo)', () => {
    const flexiPointe = { offerType: 'SEASONAL', hc_price_winter: 0.2, hp_price_winter: 0.3, peak_day_price: 0.8 }
    expect(offerUncoloredDays(flexiPointe, counts)).toBe(3)
  })

  it.each([
    { offerType: 'SEASONAL', hc_price_winter: 0.2, hp_price_winter: 0.3, peak_day_price: 0 },
    { offerType: 'SEASONAL', hc_price_winter: 0.2, hp_price_winter: 0.3, peak_day_price: null },
    { offerType: 'ZEN_FLEX', hc_price_winter: 0.2, hp_price_winter: 0.3, peak_day_price: 0.8 },
    { offerType: 'EJP', ejp_normal: 0.15, ejp_peak: null },
    { offerType: 'BASE' },
    { offerType: 'HC_HP' },
  ])('ignore les couleurs pour une offre qui ne les lit pas ($offerType)', offer => {
    expect(offerUncoloredDays(offer, counts)).toBe(0)
  })
})
