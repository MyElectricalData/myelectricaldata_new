// Jour YYYY-MM-DD en toutes lettres (« 10 juin 2024 »), lu en UTC pour ne pas glisser d'un jour selon le fuseau
const formatDayLong = (day: string): string =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' })

/** Bornes des jours signalés par un bandeau : « le … » ou « du … au … », vide si elles manquent */
export const noticeDayRange = (first?: string, last?: string): string => {
  if (!first || !last) return ''
  return first === last ? ` le ${formatDayLong(first)}` : ` du ${formatDayLong(first)} au ${formatDayLong(last)}`
}
