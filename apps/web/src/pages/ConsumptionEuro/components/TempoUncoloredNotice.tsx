import type { YearlyCost } from '../types/euro.types'

// Jour YYYY-MM-DD en toutes lettres (« 10 juin 2024 »), lu en UTC pour ne pas glisser d'un jour selon le fuseau
const formatDayLong = (day: string): string =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' })

// Tempo (MED-273) : jours sans couleur d'une période, exclus du calcul
const tempoUncoloredText = (period: YearlyCost, which: string): string | null => {
  const count = period.tempoUncoloredDays ?? 0
  if (count === 0) return null
  const plural = count > 1
  const first = period.tempoUncoloredFirstDay
  const last = period.tempoUncoloredLastDay
  const range = first && last
    ? first === last ? ` le ${formatDayLong(first)}` : ` du ${formatDayLong(first)} au ${formatDayLong(last)}`
    : ''
  return `${which} : ${count} ${plural ? 'jours' : 'jour'} sans couleur Tempo${range}, ${plural ? 'exclus' : 'exclu'} des euros et des kWh.`
}

interface TempoUncoloredNoticeProps {
  yearlyCosts: YearlyCost[]
}

// Bandeau de page (MED-273) : rendu hors des sections repliables, car toutes affichent des totaux amputés de ces jours
export function TempoUncoloredNotice({ yearlyCosts }: TempoUncoloredNoticeProps) {
  const [currentYear, previousYear] = yearlyCosts
  if (!currentYear) return null
  const lines = [
    tempoUncoloredText(currentYear, 'Période courante'),
    previousYear ? tempoUncoloredText(previousYear, 'Période précédente') : null,
  ].filter((line): line is string => line !== null)
  if (lines.length === 0) return null

  return (
    <div className="mb-6 p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg text-xs text-amber-800 dark:text-amber-200 space-y-1">
      {lines.map(line => <p key={line}>{line}</p>)}
      <p>
        Sans couleur connue, leur prix ne peut pas être calculé : les kWh de cette page peuvent donc être inférieurs à ceux de la page Consommation kWh.
      </p>
    </div>
  )
}
