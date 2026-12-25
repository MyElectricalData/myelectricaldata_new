import type { YearlyCost } from '../types/euro.types'
import { noticeDayRange } from './noticeDays'

const unknownGridText = (period: YearlyCost, which: string): string | null => {
  const count = period.unknownGridDays ?? 0
  if (count === 0) return null
  const days = count > 1 ? 'jours' : 'jour'
  return `${which} : ${count} ${days} sans grille connue${noticeDayRange(period.unknownGridFirstDay, period.unknownGridLastDay)}.`
}

interface RegulatedGridNoticeProps {
  yearlyCosts: YearlyCost[]
}

// Tarif réglementé (MED-284) : jours chiffrés sans connaître leur grille, signalés hors des sections repliables
export function RegulatedGridNotice({ yearlyCosts }: RegulatedGridNoticeProps) {
  const [currentYear, previousYear] = yearlyCosts
  const lines = [
    currentYear ? unknownGridText(currentYear, 'Période courante') : null,
    previousYear ? unknownGridText(previousYear, 'Période précédente') : null,
  ].filter((line): line is string => line !== null)
  if (lines.length === 0) return null

  return (
    <div className="mb-6 p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg text-xs text-amber-800 dark:text-amber-200 space-y-1">
      {lines.map(line => <p key={line}>{line}</p>)}
      <p>
        Le prix du tarif réglementé manque au catalogue pour ces jours : ils sont chiffrés au prix de l'offre choisie, leur coût est donc approximatif.
      </p>
    </div>
  )
}
