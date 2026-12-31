import type { CSSProperties } from 'react'
import type { MonthlyCost, YearlyCost } from '../types/euro.types'

const MONTH_NAMES = [
  'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
  'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre'
]

export type EuroMonthRow = Record<string, string | number>

// Rang absolu d'un mois « YYYY-MM », sans Date pour ne dépendre d'aucun fuseau
const monthIndex = (month: string): number => Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7)) - 1

// « déc. 2025 / 2024 » : mois de chaque période à ce rang, sans citer celle qui n'a pas ce mois
const doubleMonthLabel = (months: Array<MonthlyCost | undefined>): string | undefined => {
  const [first, ...others] = months.filter((m): m is MonthlyCost => !!m)
  return first && [first.monthLabel, ...others.map(m => m.month.slice(0, 4))].join(' / ')
}

/**
 * Lignes par mois de la page Euro, communes à la courbe, aux barres et au tableau comparatif (MED-308).
 *
 * Les périodes, de la plus récente à la plus ancienne, sont alignées en décalant chacune d'un an par rang. Sans mois
 * présent deux fois, l'axe garde ses douze mois de janvier à décembre. Une période coupée en cours de mois touche deux
 * fois le même mois du calendrier (déc. 2025 et déc. 2026) : l'axe devient chronologique et ce mois y a deux points
 * nommés, jamais un seul des deux ni leur somme.
 */
export function euroMonthRows(
  yearlyCosts: YearlyCost[],
  valuesOf: (year: string, month: MonthlyCost | undefined) => EuroMonthRow,
): EuroMonthRow[] {
  const aligned = yearlyCosts.map((year, rank) => new Map(year.months.map(m => [monthIndex(m.month) + 12 * rank, m])))
  const ranks = Array.from(new Set(aligned.flatMap(months => Array.from(months.keys())))).sort((a, b) => a - b)
  const countOf = (calendarMonth: number) => ranks.filter(rank => rank % 12 === calendarMonth).length
  const hasDoubleMonth = MONTH_NAMES.some((_, calendarMonth) => countOf(calendarMonth) > 1)

  // Mois double : axe continu, un mois sans aucun relevé garde sa ligne à zéro
  const axis = hasDoubleMonth
    ? Array.from({ length: ranks[ranks.length - 1] - ranks[0] + 1 }, (_, i) => ranks[0] + i)
    : MONTH_NAMES.map((_, calendarMonth) => ranks.find(rank => rank % 12 === calendarMonth) ?? calendarMonth)

  const rows = axis.map(rank => {
    const calendarMonth = rank % 12
    const months = aligned.map(period => period.get(rank))
    const row: EuroMonthRow = {
      month: (countOf(calendarMonth) > 1 && doubleMonthLabel(months)) || MONTH_NAMES[calendarMonth],
    }
    yearlyCosts.forEach(({ year }, i) => {
      const month = months[i]
      Object.assign(row, valuesOf(year, month))
      if (hasDoubleMonth && month) {
        row[`${year}_point`] = `${month.monthLabel}, ${month.daysWithData} jour${month.daysWithData > 1 ? 's' : ''}`
      }
    })
    return row
  })

  // Historique court : chaque extrémité n'a qu'une période, et c'est le même mois réel, coupé en deux
  const first = rows[0]
  const last = rows[rows.length - 1]
  if (first.month === last.month) {
    first.month = `${first.month} (fin)`
    last.month = `${last.month} (début)`
  }
  return rows
}

/** Nom d'une série dans l'infobulle, avec le mois exact et les jours couverts du point quand l'axe a un mois double */
export function euroSeriesName(name: string, item?: { dataKey?: unknown; payload?: EuroMonthRow }): string {
  const year = String(item?.dataKey ?? '').replace(/_(HC|HP|Abo)$/, '')
  const point = item?.payload?.[`${year}_point`]
  return point ? `${name} (${point})` : name
}

/** Axe des mois : treize points, dont deux libellés longs, tous affichés en entier même sur mobile */
export const euroMonthAxisProps = (rows: EuroMonthRow[]) =>
  rows.length > MONTH_NAMES.length ? { height: 80, interval: 0 as const } : { height: 60 }

/** Infobulle d'un axe à mois double : lignes plus longues, repliées sur mobile pour que le montant reste visible */
export const euroTooltipStyles = (rows: EuroMonthRow[]): { content?: CSSProperties; item?: CSSProperties } =>
  rows.length > MONTH_NAMES.length
    ? { content: { fontSize: 12, whiteSpace: 'normal', maxWidth: 'calc(100vw - 165px)' }, item: { padding: '1px 0' } }
    : {}
