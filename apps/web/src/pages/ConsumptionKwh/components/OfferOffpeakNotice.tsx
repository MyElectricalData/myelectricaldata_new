import { Info } from 'lucide-react'
import { formatOffpeakRanges, hasOffpeakRanges, parseFullOffpeakDays, parseOffpeakHours, parseOffpeakSeasons } from '@/utils/offpeakHours'
import type { OfferOffpeakRule } from '@/utils/offerOffpeak'

// Deux jeudis ouvrés, un par saison : les plages citées sont celles que la règle applique, jamais recopiées ici
const WINTER_WEEKDAY = '2026-01-15'
const SUMMER_WEEKDAY = '2026-07-16'

/** Heures creuses de semaine, en toutes lettres */
function weekdayText(rule: OfferOffpeakRule): string {
  const rangesOf = (day: string) => formatOffpeakRanges(rule.rangesAt(day) ?? [])
  switch (rule.weekday) {
    case 'season':
      return `${rangesOf(WINTER_WEEKDAY)} de novembre à mars, ${rangesOf(SUMMER_WEEKDAY)} d'avril à octobre`
    case 'night':
      return rangesOf(WINTER_WEEKDAY)
    case 'meter':
      return 'heures creuses de votre compteur'
  }
}

/**
 * Périodes où les heures creuses du compteur manquent, donc comptées en 22h-6h : une saison laissée vide ou les jours
 * d'avant la date de début, sans plage habituelle pour prendre le relais (offpeakRangesResolver). '' : toute l'année ;
 * null : aucune. Des jours cochés entièrement creux suffisent : le reste est alors en heures pleines.
 */
function unknownMeterPeriods(meterHours: unknown): string | null {
  if (!hasOffpeakRanges(meterHours)) return ''
  const seasons = parseOffpeakSeasons(meterHours)
  const isCovered = parseOffpeakHours(meterHours as Parameters<typeof parseOffpeakHours>[0]).length > 0
    || parseFullOffpeakDays(meterHours).length > 0
  if (!seasons || isCovered) return null
  const periods = [
    seasons.winter.length === 0 && 'de novembre à mars',
    seasons.summer.length === 0 && "d'avril à octobre",
    seasons.since && `avant le ${seasons.since.split('-').reverse().join('/')}`,
  ].filter(Boolean)
  return periods.length > 0 ? ` ${periods.join(' et ')}` : null
}

/**
 * MED-313 : l'offre choisie impose tout ou partie de ses heures creuses (FlexiWatt 2 saisons, offres de week-end).
 * La mention dit la règle appliquée, la même que la page Euro, et l'hypothèse 22h-6h quand la semaine suit le
 * compteur et que ses plages sont inconnues, toute l'année ou en partie. Fournisseur introuvable : la règle des offres
 * de week-end en dépend, elle est donc donnée comme provisoire (FlexiWatt 2 saisons est reconnue par son nom).
 */
export function OfferOffpeakNotice({ rule, meterHours, isProviderMissing = false }: {
  rule: OfferOffpeakRule
  meterHours: unknown
  isProviderMissing?: boolean
}) {
  const unknownPeriods = rule.weekday === 'meter' ? unknownMeterPeriods(meterHours) : null
  return (
    <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
      <div className="flex items-start gap-2">
        <Info className="text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" size={16} />
        <div className="space-y-1 text-xs text-blue-800 dark:text-blue-300">
          <p>
            Répartition selon les règles de votre offre : {rule.holidays ? 'week-ends et jours fériés' : 'week-ends'} entièrement
            en heures creuses ; en semaine : {weekdayText(rule)}.
            {rule.weekday !== 'meter' && ' Les plages enregistrées pour votre compteur ne sont pas utilisées ici.'}
          </p>
          {isProviderMissing && rule.kind === 'weekend' && (
            <p>
              Fournisseur de votre offre non identifié : c'est la règle générale de ce type d'offre. Celle de votre contrat
              peut différer pour les jours fériés et la semaine. Rechargez la page pour réessayer.
            </p>
          )}
          {unknownPeriods !== null && (
            <p>
              Heures creuses de votre compteur inconnues{unknownPeriods} : 22h-6h supposées en semaine. Vous pouvez les saisir sur la
              carte de votre compteur, dans le Tableau de bord.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
