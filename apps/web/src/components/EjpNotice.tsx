import { AlertTriangle, Info } from 'lucide-react'
import { EJP_PEAK_HOURS, type EjpUnknownDays } from '@/utils/ejp'

const frenchDay = (day: string) => day.split('-').reverse().join('/')

/** Issue #299 : répartition d'un PDL en EJP, et jours exclus faute de calendrier */
export function EjpNotice({ unknownDays }: { unknownDays?: EjpUnknownDays }) {
  return (
    <div className="mb-4 space-y-2 text-xs">
      <p className="flex items-start gap-2 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg text-blue-800 dark:text-blue-300">
        <Info className="flex-shrink-0 mt-0.5" size={16} />
        <span>
          Option EJP : heures de pointe de {EJP_PEAK_HOURS} les jours EJP publiés par EDF, 22 au plus entre le 1er novembre
          et le 31 mars. Tout le reste est en heures normales.
        </span>
      </p>
      {unknownDays && (
        <p role="status" className="flex items-start gap-2 p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg text-amber-800 dark:text-amber-200">
          <AlertTriangle className="flex-shrink-0 mt-0.5" size={16} />
          <span>
            {unknownDays.count === 1
              ? `Le ${frenchDay(unknownDays.firstDay)} est absent du calendrier EJP : il est exclu de ce calcul.`
              : `${unknownDays.count} jours entre le ${frenchDay(unknownDays.firstDay)} et le ${frenchDay(unknownDays.lastDay)} sont absents du calendrier EJP : ils sont exclus de ce calcul.`}
            {unknownDays.firstDay < '2019-11-01' && ' EDF ne publie rien avant novembre 2019.'}
          </span>
        </p>
      )}
    </div>
  )
}
