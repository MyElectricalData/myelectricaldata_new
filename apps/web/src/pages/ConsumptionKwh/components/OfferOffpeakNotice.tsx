import { Info } from 'lucide-react'
import { formatOffpeakRanges, hasOffpeakRanges } from '@/utils/offpeakHours'
import type { OfferOffpeakRule } from '@/utils/offerOffpeak'

// Deux jeudis ouvrés, un par saison : les plages citées sont celles que la règle applique, jamais recopiées ici
const WINTER_WEEKDAY = '2026-01-15'
const SUMMER_WEEKDAY = '2026-07-16'

/** Heures creuses de semaine, en toutes lettres */
function weekdayText(rule: OfferOffpeakRule): string {
  const rangesOf = (day: string) => formatOffpeakRanges(rule.rangesAt(day) ?? [])
  switch (rule.weekday) {
    case 'season':
      return `de ${rangesOf(WINTER_WEEKDAY)} de novembre à mars, ${rangesOf(SUMMER_WEEKDAY)} d'avril à octobre`
    case 'night':
      return `de ${rangesOf(WINTER_WEEKDAY)}`
    case 'meter':
      return 'de votre compteur'
  }
}

/**
 * MED-313 : l'offre choisie impose tout ou partie de ses heures creuses (FlexiWatt 2 saisons, offres de week-end).
 * La mention dit la règle appliquée, la même que la page Euro, et l'hypothèse 22h-6h quand la semaine suit le
 * compteur et que ses plages sont inconnues.
 */
export function OfferOffpeakNotice({ rule, meterHours }: { rule: OfferOffpeakRule; meterHours: unknown }) {
  const isMeterUnknown = rule.weekday === 'meter' && !hasOffpeakRanges(meterHours)
  return (
    <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
      <div className="flex items-start gap-2">
        <Info className="text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" size={16} />
        <div className="space-y-1 text-xs text-blue-800 dark:text-blue-300">
          <p>
            Répartition selon les règles de votre offre : {rule.holidays ? 'week-ends et jours fériés' : 'week-ends'} entièrement
            en heures creuses ; en semaine, heures creuses {weekdayText(rule)}.
            {rule.weekday !== 'meter' && ' Les plages enregistrées pour votre compteur ne sont pas utilisées ici.'}
          </p>
          {isMeterUnknown && (
            <p>
              Heures creuses de votre compteur inconnues : 22h-6h supposées en semaine. Vous pouvez les saisir sur la
              carte de votre compteur, dans le Tableau de bord.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
