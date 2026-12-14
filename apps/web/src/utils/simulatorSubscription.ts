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
  }
  return months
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
