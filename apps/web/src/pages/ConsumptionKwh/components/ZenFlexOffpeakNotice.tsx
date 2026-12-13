import { Info } from 'lucide-react'

/**
 * MED-237 : l'offre choisie pour le PDL est EDF Zen Week-End Option Flex. Ses heures creuses sont fixées
 * par EDF, tous les jours, week-end compris : la répartition suit cette grille, comme la page Euro et les
 * exports, et non les plages d'heures creuses remontées par Enedis.
 */
export function ZenFlexOffpeakNotice() {
  return (
    <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
      <div className="flex items-start gap-2">
        <Info className="text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" size={16} />
        <p className="text-xs text-blue-800 dark:text-blue-300">
          Répartition sur 13h-18h et 20h-8h, les heures creuses fixées par EDF pour l'Option Flex de votre
          offre, tous les jours, week-end compris, et non les plages d'heures creuses remontées par Enedis.
        </p>
      </div>
    </div>
  )
}
