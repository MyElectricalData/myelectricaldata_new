import { describe, expect, it } from 'vitest'
import { buildMeasure } from '@/utils/enedisMeasure'
import { consumptionPointsFromMeasures } from '@/utils/simulatorReadings'

function journee(jour: string) {
  const creneaux = Array.from({ length: 48 }, (_, i) => i)
  if (jour === '2025-10-26') creneaux.splice(6, 0, 4, 5)
  if (jour === '2025-03-30') creneaux.splice(4, 2)
  return creneaux.map((creneau, i) => {
    const heure = String(Math.floor(creneau / 2)).padStart(2, '0')
    const minute = creneau % 2 === 0 ? '00' : '30'
    return { date: `${jour} ${heure}:${minute}:00`, value: 100 + i, interval_length: 'PT30M' }
  })
}

const somme = (points: { value: number }[]) => points.reduce((total, point) => total + point.value, 0)
const options = { grandeurMetier: 'CONS' as const, unite: 'W', pas: 'PT30M' }

describe('Énergie des relevés du simulateur', () => {
  it.each([
    { jour: '2025-10-26', nombre: 50, pointsADeuxHeures: 4 },
    { jour: '2025-03-30', nombre: 46, pointsADeuxHeures: 0 },
  ])('convertit les $nombre demi-heures du $jour en Wh', ({ jour, nombre, pointsADeuxHeures }) => {
    const lectures = journee(jour)
    const points: { date: string; dateOnly: string; value: number; hour: number; minute: number; durationMinutes: number }[] =
      consumptionPointsFromMeasures([buildMeasure(lectures, options)])

    expect(points).toHaveLength(nombre)
    expect(points.filter(point => point.hour === 2)).toHaveLength(pointsADeuxHeures)
    expect(somme(points)).toBe(somme(lectures) * 0.5)
    expect(points).toEqual(lectures.map(({ date, value }) => ({
      date, dateOnly: jour, hour: Number(date.slice(11, 13)), minute: Number(date.slice(14, 16)), durationMinutes: 30, value: value * 0.5,
    })))
  })

  it('compte une seule fois les 50 relevés du jour d’hiver reçu deux fois', () => {
    const lectures = journee('2025-10-26')
    const mesure = buildMeasure([...lectures, ...lectures], options)
    const points = consumptionPointsFromMeasures([mesure])
    expect(points).toHaveLength(50)
    expect(somme(points)).toBe(somme(lectures) * 0.5)
  })

  it('conserve 48 points malgré un doublon sur une journée ordinaire', () => {
    const lectures = journee('2025-10-25')
    const mesure = buildMeasure([...lectures, { ...lectures[4], value: 999 }], options)
    const points = consumptionPointsFromMeasures([mesure])
    expect(points).toHaveLength(48)
    expect(somme(points)).toBe(somme(lectures) * 0.5)
  })
})
