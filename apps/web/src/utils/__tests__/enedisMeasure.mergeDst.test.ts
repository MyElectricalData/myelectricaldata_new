import { describe, expect, it } from 'vitest'
import { buildMeasure, getReadings, mergeMeasures } from '@/utils/enedisMeasure'

const jour = '2025-10-26'
const creneaux = Array.from({ length: 48 }, (_, i) => i)
const demiHeures = [...creneaux.slice(0, 6), 4, 5, ...creneaux.slice(6)]
const lectures = demiHeures.map((creneau, i) => {
  const heure = String(Math.floor(creneau / 2)).padStart(2, '0')
  const minute = creneau % 2 === 0 ? '00' : '30'
  return { date: `${jour} ${heure}:${minute}:00`, value: 100 + i }
})
const options = { grandeurMetier: 'CONS' as const, unite: 'W', pas: 'PT30M' }
const somme = (points: { value: number }[]) => points.reduce((total, point) => total + point.value, 0)

describe('Fusion du cache lors du passage à l’heure d’hiver', () => {
  it.each([48, 50])('remplace les %i relevés du cache par les 50 de la passerelle', nombre => {
    const anciens = (nombre === 48 ? lectures.filter((_, i) => i !== 6 && i !== 7) : lectures)
      .map(point => ({ ...point, value: point.value + 1000 }))
    const fusion = mergeMeasures(buildMeasure(anciens, options), buildMeasure(lectures, options), {
      ...options, start: jour, end: jour,
    })
    const points = getReadings(fusion)

    expect(points).toHaveLength(50)
    expect(somme(points)).toBe(somme(lectures))
    // Le tri conserve l’ordre été puis hiver entre deux horodatages identiques.
    expect(points).toEqual([...lectures].sort((a, b) => a.date.localeCompare(b.date)))
  })
})

// Consigne de la pilote MED-135 : rang et dédoublonnage par LOT source. À la fusion, pour un horodatage de
// l'heure répétée, on garde le lot qui en porte le plus, jamais l'addition des arrivées (sinon l'ancienne
// 02:00 et la première neuve compteraient la même occurrence deux fois et la seconde serait perdue).
describe('Fusion par lot de l’heure répétée', () => {
  const fusionner = (anciens: typeof lectures, neufs: typeof lectures) =>
    getReadings(mergeMeasures(buildMeasure(anciens, options), buildMeasure(neufs, options), {
      ...options, start: jour, end: jour,
    }))
  const occurrences = <T extends { date: string }>(points: T[], heure: string) =>
    points.filter(point => point.date === `${jour} ${heure}:00`)

  it('cache à 48 points puis lecture à 50 : les deux 02:00 viennent de la lecture neuve', () => {
    const anciens = lectures.filter((_, i) => i !== 6 && i !== 7).map(point => ({ ...point, value: point.value + 1000 }))
    const points = fusionner(anciens, lectures)
    expect(occurrences(points, '02:00').map(point => point.value)).toEqual([104, 106])
    expect(occurrences(points, '02:30').map(point => point.value)).toEqual([105, 107])
  })

  it('cache à 50 points puis lecture repliée à 48 : les deux occurrences du cache restent', () => {
    const anciens = lectures.map(point => ({ ...point, value: point.value + 1000 }))
    const neufs = lectures.filter((_, i) => i !== 6 && i !== 7)
    const points = fusionner(anciens, neufs)
    expect(points).toHaveLength(50)
    expect(occurrences(points, '02:00').map(point => point.value)).toEqual([1104, 1106])
    expect(occurrences(points, '02:30').map(point => point.value)).toEqual([1105, 1107])
    // Hors heure répétée, la lecture neuve gagne
    expect(occurrences(points, '03:00').map(point => point.value)).toEqual([108])
  })

  it('lecture qui commence à 02:30 le 26/10 avec une seule occurrence : ni perte ni doublon', () => {
    const anciens = lectures.map(point => ({ ...point, value: point.value + 1000 }))
    // Période partielle : la seule 02:30 reçue (hiver), puis 03:00 à 23:30
    const neufs = lectures.slice(7)
    expect(neufs[0].date).toBe(`${jour} 02:30:00`)
    const points = fusionner(anciens, neufs)
    expect(points).toHaveLength(50)
    expect(occurrences(points, '02:00')).toHaveLength(2)
    expect(occurrences(points, '02:30')).toHaveLength(2)
  })

  it('lecture seule qui commence à 02:30 le 26/10 : une occurrence, rien d’inventé', () => {
    const neufs = lectures.slice(7)
    const points = getReadings(buildMeasure(neufs, options))
    const fusion = fusionner([], neufs)
    expect(fusion).toHaveLength(points.length)
    expect(occurrences(fusion, '02:30')).toHaveLength(1)
  })
})
