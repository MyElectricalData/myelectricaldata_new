import { describe, expect, it } from 'vitest'
import type { MonthlyCost, YearlyCost } from '../../types/euro.types'
import { euroMonthRows } from '../euroMonths'

const LABELS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']
const period = (year: string, first: number, last: number) => ({
  year,
  months: Array.from({ length: last - first + 1 }, (_, i) => ({
    month: `2026-${String(first + i).padStart(2, '0')}`,
    monthLabel: `${LABELS[first + i - 1]} 2026`,
    totalCost: 1,
    daysWithData: 10,
  } as MonthlyCost)),
} as YearlyCost)

describe('euroMonthRows (MED-308)', () => {
  it('historique d’un an seulement, coupé au 13 octobre : les deux parties du même mois ont des noms différents', () => {
    // Période entamée le 13/10/2026, période précédente connue depuis janvier 2026 seulement
    const rows = euroMonthRows([period('2026-2027', 10, 12), period('2025-2026', 1, 10)], (year, m) => ({ [year]: m?.totalCost ?? 0 }))
    const labels = rows.map(row => row.month)
    expect(labels[0]).toBe('oct. 2026 (fin)')
    expect(labels[labels.length - 1]).toBe('oct. 2026 (début)')
    expect(new Set(labels).size).toBe(13)
  })
})
