import { describe, expect, it } from 'vitest'
import { dedupeReadings } from '@/utils/enedisMeasure'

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

describe('Déduplication des relevés Enedis', () => {
  it('conserve les 50 puissances du passage à l’heure d’hiver dans leur ordre d’arrivée', () => {
    const attendus = journee('2025-10-26')
    const lectures = dedupeReadings([...attendus])
    expect(lectures).toHaveLength(50)
    expect(lectures).toEqual(attendus)
    expect(somme(lectures)).toBe(somme(attendus))
  })

  it('conserve une seule journée quand deux lots contiennent les mêmes 50 relevés', () => {
    const attendus = journee('2025-10-26')
    expect(dedupeReadings([...attendus, ...attendus])).toEqual(attendus)
  })

  it.each([
    { date: '2025-10-25 02:00:00', nombre: 2, gardes: 1 },
    { date: '2024-10-26 02:00:00', nombre: 2, gardes: 1 },
    { date: '2024-10-27 02:00:00', nombre: 2, gardes: 2 },
    { date: '2025-10-26 02:00:00', nombre: 3, gardes: 2 },
    { date: '2025-10-26T02:00:00', nombre: 2, gardes: 2 },
  ])('à $date, garde les $gardes premiers relevés sur $nombre', ({ date, nombre, gardes }) => {
    const points = Array.from({ length: nombre }, (_, i) => ({ date, value: 100 + i }))
    const attendus = points.slice(0, gardes)
    expect(dedupeReadings(points)).toEqual(attendus)
  })

  it('garde la valeur fraîche d’un jour ordinaire servi deux fois dans un lot de la passerelle', () => {
    // Ordre de /detail/batch : points frais d'Enedis puis cache, tri stable par horodatage (frais avant
    // périmé). Depuis MED-268 la passerelle ne sert plus le doublon ; un serveur plus ancien, si.
    const frais = journee('2025-11-05')
    const perimes = frais.slice(0, 30).map((point) => ({ ...point, value: 1 }))
    const lot = [...frais, ...perimes].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
    expect(dedupeReadings(lot)).toEqual(frais)
  })

  it('conserve les 46 relevés du passage à l’heure d’été', () => {
    const attendus = journee('2025-03-30')
    const lectures = dedupeReadings([...attendus])
    expect(lectures).toHaveLength(46)
    expect(lectures).toEqual(attendus)
  })
})
