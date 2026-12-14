/**
 * Proratisation de l'abonnement dans le simulateur (issue #279, MED-242).
 *
 * L'abonnement est facturé au mois calendaire : un jour couvert vaut 1 / (jours de son mois).
 * Une année complète (bissextile ou non, civile ou glissante) vaut donc exactement 12 mois,
 * là où l'ancien calcul (jours / 30,44) donnait 11,99 ou 12,02.
 */

const DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/

/** Nombre de jours du mois (month de 1 à 12), en UTC pour ignorer les changements d'heure. */
const daysInMonth = (year: number, month: number): number => new Date(Date.UTC(year, month, 0)).getUTCDate()

/**
 * Nombre de mois facturés pour une liste de jours `YYYY-MM-DD` couverts par des données.
 * Doublons et chaînes invalides ignorés ; l'ordre est indifférent.
 */
export function billedMonthsFromDays(days: Iterable<string>): number {
  const unique = new Set(days)
  const valid: string[] = []
  let months = 0
  for (const day of unique) {
    const match = DAY_RE.exec(day)
    if (!match) continue
    const year = Number(match[1])
    const month = Number(match[2])
    const dayOfMonth = Number(match[3])
    if (month < 1 || month > 12) continue
    const length = daysInMonth(year, month)
    if (dayOfMonth < 1 || dayOfMonth > length) continue
    months += 1 / length
    valid.push(day)
  }
  // Une année glissante sans trou vaut 12 mois pile, même quand ses deux bouts tombent dans des
  // février de durées différentes (15/29 + 14/28 donnerait 12,02 mois).
  if (isContiguousYear(valid)) return 12
  return months
}

const DAY_MS = 24 * 60 * 60 * 1000

/** Les jours (valides, sans doublon) couvrent sans trou une année glissante : du J au J-1 un an plus tard. */
function isContiguousYear(days: string[]): boolean {
  if (days.length < 365 || days.length > 366) return false
  const sorted = [...days].sort()
  const first = sorted[0]
  const last = sorted[sorted.length - 1]
  const [year, month, day] = first.split('-').map(Number)
  // Date.UTC normalise le 29 février + 1 an en 1er mars, d'où un dernier jour au 28 février.
  const expectedLast = new Date(Date.UTC(year + 1, month - 1, day) - DAY_MS).toISOString().slice(0, 10)
  const spanDays = (Date.parse(`${last}T00:00:00Z`) - Date.parse(`${first}T00:00:00Z`)) / DAY_MS + 1
  return last === expectedLast && spanDays === sorted.length
}

/**
 * Prix mensuel affiché dans le détail « prix × N mois » : deux décimales au moins, jusqu'à cinq
 * (précision des offres), pour que la multiplication affichée retombe sur le montant calculé.
 */
export function formatMonthlyPrice(value: string | number | undefined | null): string {
  const price = typeof value === 'string' ? parseFloat(value) : value
  if (typeof price !== 'number' || !Number.isFinite(price)) return '0.00'
  return price.toFixed(5).replace(/(\.\d{2}\d*?)0+$/, '$1')
}

export interface SubscriptionPeriodDescription {
  /** La période vaut 12 mois une fois arrondie au centième. */
  isAnnual: boolean
  /** « 12 mois », « 1,35 mois », « 5 mois ». */
  monthsText: string
  /** « €/an » pour une année, « € » sinon. */
  costSuffix: string
  /** « annuel » ou « sur la période (N jours) ». */
  periodText: string
}

const formatMonths = (months: number): string =>
  new Intl.NumberFormat('fr-FR', { minimumFractionDigits: 0, maximumFractionDigits: 2 }).format(months)

/** Libellés de l'abonnement et des totaux selon la durée réellement couverte. */
export function describeSubscriptionPeriod(months: number, periodDays: number): SubscriptionPeriodDescription {
  const rounded = Math.round(months * 100) / 100
  if (rounded === 12) {
    return { isAnnual: true, monthsText: '12 mois', costSuffix: '€/an', periodText: 'annuel' }
  }
  return {
    isAnnual: false,
    monthsText: `${formatMonths(rounded)} mois`,
    costSuffix: '€',
    periodText: `sur la période (${periodDays} ${periodDays > 1 ? 'jours' : 'jour'})`,
  }
}
