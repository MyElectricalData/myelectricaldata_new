import { Info } from 'lucide-react'

/**
 * MED-236 (#274) : un PDL en Tempo dont Enedis ne remonte aucune plage HC est réparti sur 22 h-6 h, les
 * heures creuses Tempo fixées au niveau national. La mention le dit, pour qu'une saisie reste possible
 * si le compteur suit une autre plage.
 */
export function TempoDefaultOffpeakNotice() {
  return (
    <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
      <div className="flex items-start gap-2">
        <Info className="text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" size={16} />
        <p className="text-xs text-blue-800 dark:text-blue-300">
          Répartition sur 22 h-6 h, les heures creuses Tempo par défaut : aucune plage d'heures creuses
          n'a été remontée par Enedis pour ce PDL. Vous pouvez saisir vos plages dans le contrat du PDL.
        </p>
      </div>
    </div>
  )
}
