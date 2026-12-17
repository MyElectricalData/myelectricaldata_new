import { AlertTriangle } from 'lucide-react'
import { Link } from 'react-router-dom'
import { describeSimulatorCoverage, type SimulatorCoverage } from '@/utils/simulatorCoverage'

interface CoverageWarningProps {
  coverage: SimulatorCoverage | null
  oldestAvailableDate?: string | null
}

/**
 * Bandeau de couverture partielle d'une simulation (MED-255, #279) : plage réellement
 * couverte, jours manquants, lien vers la page Consommation quand ils sont récupérables.
 * Ne rend rien pour une période couverte (à la tolérance de fin près).
 */
export function CoverageWarning({ coverage, oldestAvailableDate }: CoverageWarningProps) {
  const lines = coverage ? describeSimulatorCoverage(coverage, oldestAvailableDate) : null
  if (!coverage || !lines) return null
  const recoverable = coverage.missingDays > coverage.missingBeforeOldestAvailable

  return (
    <div
      role="alert"
      data-testid="simulator-coverage-warning"
      className="mx-6 mb-4 p-4 rounded-lg bg-amber-50 dark:bg-amber-900/20 border border-amber-300 dark:border-amber-700"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle className="flex-shrink-0 text-amber-600 dark:text-amber-400 mt-0.5" size={20} />
        <div className="text-sm text-amber-800 dark:text-amber-200 space-y-1">
          <p className="font-semibold">Données incomplètes sur la période simulée</p>
          {lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
          {recoverable && (
            <p>
              Pour compléter l'historique, récupérez les données manquantes depuis la page{' '}
              <Link to="/consumption_kwh" className="font-semibold underline hover:text-amber-900 dark:hover:text-amber-100">
                Consommation
              </Link>
              , puis relancez la simulation.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
