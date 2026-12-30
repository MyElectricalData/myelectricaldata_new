import { describe, expect, it } from 'vitest'
import { dedupeLots } from '@/utils/enedisMeasure'

const values = (lots: ReturnType<typeof dedupeLots>) => lots.map(lot => lot.map(reading => reading.value))

describe('dedupeLots (MED-308)', () => {
  it('garde les lots séparés et donne chaque horodatage au premier lot', () => {
    const lots = dedupeLots([
      [{ date: '2026-01-01T00:00:00', value: 1 }, { date: '2026-01-01T00:30:00', value: 2 }],
      [{ date: '2026-01-01T00:30:00', value: 20 }, { date: '2026-01-01T01:00:00', value: 30 }],
    ])
    expect(values(lots)).toEqual([[1, 2], [30]])
  })

  it('un relevé illisible n’évince pas la valeur d’un autre lot', () => {
    const date = '2026-01-01T00:00:00'
    expect(values(dedupeLots([[{ date, value: NaN }, { date: '', value: 9 }], [{ date, value: 5 }]]))).toEqual([[], [5]])
  })

  it('une date impossible est écartée : elle ferait boucler sans fin le découpage en périodes', () => {
    const dates = ['pas une date du tout', '2026-13-01T12:00:00', '2026-01-15T25:00:00', '2026-01-01 00:00']
    expect(values(dedupeLots([dates.map((date, value) => ({ date, value }))]))).toEqual([[3]])
  })

  it('les fractions de seconde ne créent pas un second relevé', () => {
    const lots = [[{ date: '2026-01-15T12:00:00', value: 1 }], [{ date: '2026-01-15T12:00:00.000', value: 2 }]]
    expect(values(dedupeLots(lots))).toEqual([[1], []])
  })
})
