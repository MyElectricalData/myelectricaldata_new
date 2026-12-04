import { describe, it, expect } from 'vitest'
import { analysisPeriodBlocks, analysisReferenceDate } from '../historyRange'

// MED-38 : helper unique des périodes d'analyse (Consommation, HC/HP, Production, Consommation en euros, Bilan).
// Contrat : bornes à minuit UTC (les relevés journaliers sont à minuit UTC), fin INCLUSE, blocs du plus récent au
// plus ancien, chaque bloc porte la même plage un an avant (comparaison N-1).
const iso = (date: Date) => date.toISOString().slice(0, 10)
const utc = (day: string) => new Date(`${day}T00:00:00.000Z`)
const bounds = (block: { start: Date; end: Date }) => [iso(block.start), iso(block.end)]
const previousBounds = (block: { previousStart: Date; previousEnd: Date }) => [iso(block.previousStart), iso(block.previousEnd)]

describe('analysisPeriodBlocks : date personnalisée', () => {
  const custom = { day: 13, month: 10 }

  it('cas MED-38 : 13/10 décale le bloc courant, qui part du 13/10 de la dernière date disponible', () => {
    const blocks = analysisPeriodBlocks('custom', custom, utc('2026-12-03'), utc('2023-10-16'))

    expect(blocks[0].label).toBe('2026-2027')
    expect(bounds(blocks[0])).toEqual(['2026-10-13', '2026-12-03'])
    expect(previousBounds(blocks[0])).toEqual(['2025-10-13', '2025-12-03'])
  })

  it('un bloc complet va du 13/10 au 12/10 suivant, jusqu à la donnée la plus ancienne', () => {
    const blocks = analysisPeriodBlocks('custom', custom, utc('2026-12-03'), utc('2023-10-16'))

    expect(blocks.map((b) => b.label)).toEqual(['2026-2027', '2025-2026', '2024-2025', '2023-2024'])
    expect(bounds(blocks[1])).toEqual(['2025-10-13', '2026-10-12'])
    expect(previousBounds(blocks[1])).toEqual(['2024-10-13', '2025-10-12'])
    expect(bounds(blocks[3])).toEqual(['2023-10-13', '2024-10-12'])
  })

  it('référence pas encore passée cette année : le bloc courant part du 13/10 de l année précédente', () => {
    const blocks = analysisPeriodBlocks('custom', custom, utc('2026-10-05'), utc('2024-01-01'))

    expect(blocks[0].label).toBe('2025-2026')
    expect(bounds(blocks[0])).toEqual(['2025-10-13', '2026-10-05'])
  })

  it('dernière date = jour de référence : un bloc d un seul jour, tout de même présent', () => {
    const blocks = analysisPeriodBlocks('custom', custom, utc('2026-10-13'), utc('2025-06-01'))

    expect(bounds(blocks[0])).toEqual(['2026-10-13', '2026-10-13'])
  })

  it('jour invalide pour son mois (31/09) : ramené au 30/09, comme le store', () => {
    const blocks = analysisPeriodBlocks('custom', { day: 31, month: 9 }, utc('2026-12-03'), utc('2025-01-01'))

    expect(iso(blocks[0].start)).toBe('2026-09-30')
  })

  it('sans date personnalisée : année glissante, comme le store', () => {
    const custom_ = analysisPeriodBlocks('custom', undefined, utc('2026-10-14'), utc('2024-10-01'))
    const rolling = analysisPeriodBlocks('rolling', undefined, utc('2026-10-14'), utc('2024-10-01'))

    expect(custom_.map(bounds)).toEqual(rolling.map(bounds))
  })
})

describe('analysisPeriodBlocks : autres presets', () => {
  it('calendar : le 1er janvier, libellé d une seule année', () => {
    const blocks = analysisPeriodBlocks('calendar', undefined, utc('2026-12-03'), utc('2024-03-01'))

    expect(blocks.map((b) => b.label)).toEqual(['2026', '2025', '2024'])
    expect(bounds(blocks[0])).toEqual(['2026-01-01', '2026-12-03'])
    expect(previousBounds(blocks[0])).toEqual(['2025-01-01', '2025-12-03'])
    expect(bounds(blocks[1])).toEqual(['2025-01-01', '2025-12-31'])
  })

  it('tempo : du 1er septembre au 31 août', () => {
    const blocks = analysisPeriodBlocks('tempo', undefined, utc('2026-12-03'), utc('2025-01-01'))

    expect(blocks.map((b) => b.label)).toEqual(['2026-2027', '2025-2026', '2024-2025'])
    expect(bounds(blocks[0])).toEqual(['2026-09-01', '2026-12-03'])
    expect(bounds(blocks[1])).toEqual(['2025-09-01', '2026-08-31'])
  })

  it('rolling : une période par tranche d un an en arrière de la dernière date, libellée par son année de fin', () => {
    const blocks = analysisPeriodBlocks('rolling', undefined, utc('2026-10-14'), utc('2020-10-16'))

    expect(blocks.map((b) => b.label)).toEqual(['2026', '2025', '2024', '2023', '2022', '2021'])
    expect(bounds(blocks[0])).toEqual(['2025-10-15', '2026-10-14'])
    expect(previousBounds(blocks[0])).toEqual(['2024-10-15', '2025-10-14'])
  })

  it('une seule période quand l historique tient dans l année', () => {
    expect(analysisPeriodBlocks('calendar', undefined, utc('2026-10-14'), utc('2026-03-01'))).toHaveLength(1)
    expect(analysisPeriodBlocks('rolling', undefined, utc('2026-10-14'), utc('2026-03-01'))).toHaveLength(1)
  })
})

describe('analysisPeriodBlocks : bornes', () => {
  it('toutes les bornes sont à minuit UTC, sans dérive d heure d été', () => {
    const blocks = analysisPeriodBlocks('custom', { day: 13, month: 10 }, utc('2026-12-03'), utc('2023-10-16'))

    for (const block of blocks) {
      for (const date of [block.start, block.end, block.previousStart, block.previousEnd]) {
        expect(date.toISOString().endsWith('T00:00:00.000Z')).toBe(true)
      }
    }
  })

  it('29 février : la plage N-1 se ramène au 28 février, sans déborder sur mars', () => {
    const blocks = analysisPeriodBlocks('calendar', undefined, utc('2028-02-29'), utc('2027-01-01'))

    expect(bounds(blocks[0])).toEqual(['2028-01-01', '2028-02-29'])
    expect(previousBounds(blocks[0])).toEqual(['2027-01-01', '2027-02-28'])
  })

  it('blocs complets disjoints et contigus : aucun jour compté deux fois, aucun trou', () => {
    const blocks = analysisPeriodBlocks('custom', { day: 13, month: 10 }, utc('2026-12-03'), utc('2022-01-01'))
    const complete = blocks.slice(1)

    for (let i = 0; i < complete.length - 1; i++) {
      const dayAfterOlderEnd = new Date(complete[i + 1].end.getTime() + 24 * 3600 * 1000)
      expect(iso(dayAfterOlderEnd)).toBe(iso(complete[i].start))
    }
  })
})

describe('analysisReferenceDate : dernière date disponible, repli sur hier', () => {
  const now = new Date(2026, 11, 4, 10, 30) // 4 décembre 2026, heure locale

  it('part de la dernière date disponible, comme la page Consommation', () => {
    expect(iso(analysisReferenceDate('2026-12-01', now))).toBe('2026-12-01')
  })

  it('sans date disponible, hier (calendrier local) : le comportement d avant', () => {
    expect(iso(analysisReferenceDate(null, now))).toBe('2026-12-03')
    expect(iso(analysisReferenceDate(undefined, now))).toBe('2026-12-03')
  })

  it('date illisible : hier', () => {
    expect(iso(analysisReferenceDate('pas-une-date', now))).toBe('2026-12-03')
    expect(iso(analysisReferenceDate('', now))).toBe('2026-12-03')
  })

  it('date disponible dans le futur : hier, jamais une date qui n a pas eu lieu', () => {
    expect(iso(analysisReferenceDate('2027-01-15', now))).toBe('2026-12-03')
  })

  it('renvoie minuit UTC', () => {
    expect(analysisReferenceDate('2026-12-01', now).toISOString()).toBe('2026-12-01T00:00:00.000Z')
    expect(analysisReferenceDate(null, now).toISOString()).toBe('2026-12-03T00:00:00.000Z')
  })
})
