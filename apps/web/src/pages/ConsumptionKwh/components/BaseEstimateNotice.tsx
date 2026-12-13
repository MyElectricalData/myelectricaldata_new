import { Info } from 'lucide-react'

/**
 * MED-231 (#274) : un PDL en option Base n'est pas facturé en HC/HP. Quand des plages HC sont renseignées,
 * la répartition HC/HP reste affichée (comme en V1) mais comme une estimation, pour ne pas laisser croire
 * que le PDL est déjà en HC/HP.
 */
export function BaseEstimateNotice() {
  return (
    <div className="mb-4 p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg">
      <div className="flex items-start gap-2">
        <Info className="text-amber-600 dark:text-amber-400 flex-shrink-0 mt-0.5" size={16} />
        <p className="text-xs text-amber-800 dark:text-amber-300">
          Votre PDL est en option Base : cette répartition est une estimation si vous passiez en HC/HP,
          calculée sur les plages d'heures creuses renseignées pour ce PDL.
        </p>
      </div>
    </div>
  )
}
