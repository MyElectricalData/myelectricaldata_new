import { useId } from 'react'
import { Calendar } from 'lucide-react'
import { skipToken, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useAppMode } from '@/hooks/useAppMode'
import { authApi } from '@/api/auth'
import { toast } from '@/stores/notificationStore'
import { usePdlStore } from '@/stores/pdlStore'
import { getReadings } from '@/utils/enedisMeasure'
import { analysisPeriodBlocks, analysisReferenceDate } from '@/utils/historyRange'
import {
  useDatePreferencesStore,
  getTheoreticalEndDate,
  DATE_PRESET_LABELS,
  DATE_PRESET_DESCRIPTIONS,
  MONTH_LABELS,
  maxDayOfMonth,
  normalizeCustomDate,
  type CustomDate,
  type DatePreset
} from '@/stores/datePreferencesStore'

type AnalysisPeriod = Parameters<typeof authApi.saveAnalysisPeriod>[0]
type SaveResponse = Awaited<ReturnType<typeof authApi.saveAnalysisPeriod>>

// File « dernier gagnant » des PUT vers les exports (MED-183) : un seul PUT en vol, au plus une valeur en
// attente, écrasée par chaque nouveau choix. Envoyés en parallèle, deux PUT rapprochés pouvaient être traités
// dans le désordre par le serveur, qui gardait alors l'avant-dernier choix. La chaîne continue sur succès comme
// sur échec ; seule la réponse de la dernière valeur saisie (rien en attente derrière elle) met à jour le cache
// ou lève le toast. Une valeur remplacée mais enregistrée est gardée (`saved`) : si la dernière échoue, c'est
// elle que le serveur applique, et la ligne « Exports Home Assistant, MQTT et VictoriaMetrics » doit la montrer.
// État au niveau du module, pas du composant : un démontage (sortie de la page Préférences) pendant un PUT puis
// un nouveau choix au retour ne doivent pas ouvrir une seconde file concurrente. `client` est celui du dernier
// choix, c'est à son cache que la réponse s'applique.
const exportsQueue: {
  inFlight: boolean
  pending: AnalysisPeriod | null
  saved: SaveResponse | null
  client: QueryClient | null
} = { inFlight: false, pending: null, saved: null, client: null }

const sendNextToExports = () => {
  const queue = exportsQueue
  const period = queue.pending
  if (period === null) {
    queue.inFlight = false
    return
  }
  queue.pending = null
  queue.inFlight = true
  const failed = () => {
    if (queue.pending !== null) return
    if (queue.saved) queue.client?.setQueryData(['analysisPeriod'], queue.saved)
    queue.saved = null
    toast.error("Période non enregistrée pour les exports Home Assistant, MQTT et VictoriaMetrics")
  }
  authApi.saveAnalysisPeriod(period).then(
    (response) => {
      if (!response.success) failed()
      else if (queue.pending !== null) queue.saved = response
      else {
        queue.saved = null
        queue.client?.setQueryData(['analysisPeriod'], response)
      }
    },
    failed,
  ).finally(sendNextToExports)
}

const enqueueForExports = (period: AnalysisPeriod, client: QueryClient) => {
  exportsQueue.pending = period
  exportsQueue.client = client
  if (!exportsQueue.inFlight) sendNextToExports()
}

const PRESETS: DatePreset[] = ['tempo', 'rolling', 'calendar', 'custom']

const formatDisplayDate = (dateStr: string) => {
  const date = new Date(dateStr + 'T12:00:00')
  return date.toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'long',
    year: 'numeric'
  })
}

/**
 * Choix de la période d'analyse (année Tempo, glissante, calendaire ou date personnalisée).
 * Partagé entre la page « Mon compte » (mode serveur) et la page « Préférences » (mode client).
 */
export default function AnalysisPeriodSettings() {
  const { preset, customDate, setPreset, setCustomDate } = useDatePreferencesStore()
  // Plage de l'aperçu = période en cours telle que les pages la calculent (même helper, MED-38) : elle finit à la
  // dernière consommation disponible du PDL, hier sinon. Observateur sans requête : l'aperçu suit le cache.
  const selectedPdl = usePdlStore((state) => state.selectedPdl)
  const { data: cached } = useQuery<{ data?: unknown }>({
    queryKey: ['consumptionDaily', selectedPdl],
    queryFn: skipToken,
  })
  const lastAvailable = getReadings(cached?.data).reduce<string | null>((latest, reading) => {
    const day = reading.date?.slice(0, 10)
    return day && (latest === null || day > latest) ? day : latest
  }, null)
  const reference = analysisReferenceDate(lastAvailable)
  const [current] = analysisPeriodBlocks(preset, customDate, reference, reference)
  const start = current.start.toISOString().slice(0, 10)
  const end = current.end.toISOString().slice(0, 10)
  // Fin de la plage : hier, ou la dernière donnée quand la synchro a du retard (MED-38) ; annoncer la vraie
  // fin de la période quand elle est encore à venir (#240)
  const endLabel = end === analysisReferenceDate(null).toISOString().slice(0, 10) ? '(hier)' : '(dernière donnée disponible)'
  const theoreticalEnd = getTheoreticalEndDate(start)
  const showTheoreticalEnd = theoreticalEnd > end
  const { isServerMode, isClientMode } = useAppMode()

  // Mode client : chaque choix EXPLICITE est aussi enregistré côté serveur, pour les exports Home Assistant,
  // MQTT (MED-38) et VictoriaMetrics (MED-177). Rien n'est envoyé au chargement : sans choix, les exports restent en année civile.
  // Ce que les exports appliquent réellement : le choix affiché vient du navigateur (défaut Tempo, ou un choix
  // antérieur à MED-38 jamais envoyé), le serveur peut n'avoir rien (NULL = année civile) ou un autre choix
  const queryClient = useQueryClient()
  const { data: serverResponse } = useQuery({
    queryKey: ['analysisPeriod'],
    queryFn: () => authApi.getAnalysisPeriod(),
    enabled: isClientMode,
  })
  const serverPeriod = serverResponse?.success ? serverResponse.data?.analysis_period ?? null : undefined
  const displayedPeriod = (nextPreset: DatePreset, nextCustomDate: CustomDate) => ({
    preset: nextPreset,
    custom_date: nextPreset === 'custom' ? normalizeCustomDate(nextCustomDate) : null,
  })
  const exportsInSync = serverPeriod !== undefined && serverPeriod !== null &&
    JSON.stringify(serverPeriod) === JSON.stringify(displayedPeriod(preset, customDate))
  const describePeriod = (period: { preset: string; custom_date: { day: number; month: number } | null }) =>
    period.preset === 'custom' && period.custom_date
      ? `date personnalisée, ${period.custom_date.day} ${MONTH_LABELS[period.custom_date.month - 1].toLowerCase()}`
      : DATE_PRESET_LABELS[period.preset as DatePreset] ?? period.preset

  const persistForExports = (nextPreset: DatePreset, nextCustomDate: CustomDate) => {
    if (!isClientMode) return
    enqueueForExports(displayedPeriod(nextPreset, nextCustomDate), queryClient)
  }
  const choosePreset = (nextPreset: DatePreset) => {
    setPreset(nextPreset)
    persistForExports(nextPreset, customDate)
  }
  const chooseCustomDate = (nextCustomDate: CustomDate) => {
    setCustomDate(nextCustomDate)
    persistForExports(preset, nextCustomDate)
  }
  const dayId = useId()
  const monthId = useId()

  return (
    <div className="card border-teal-200 dark:border-teal-800">
      <div className="flex items-center gap-2 mb-4">
        <Calendar className="text-teal-600 dark:text-teal-400" size={24} />
        <h2 className="text-xl font-semibold">Période d'analyse</h2>
      </div>
      <div className="space-y-4">
        <p className="text-sm text-gray-600 dark:text-gray-400">
          Choisissez la période de référence des pages Consommation (kWh et euros), Production et Bilan : cartes
          et courbes annuelles, répartition HC/HP, comparaisons avec la période précédente. Le tableau de bord
          n'est pas concerné.
        </p>
        {isClientMode && (
          <p className="text-sm text-gray-600 dark:text-gray-400">
            Votre choix sert aussi aux exports Home Assistant, MQTT et VictoriaMetrics (année en cours ; pour Home
            Assistant, aussi la même période l'an dernier et la période précédente). Tant que vous n'avez rien choisi
            ici, ils restent en année civile.
          </p>
        )}
        {isClientMode && serverPeriod !== undefined && (
          <div className="flex flex-wrap items-center gap-3 text-sm" data-testid="exports-period-status">
            <span className="text-gray-700 dark:text-gray-300">
              Exports Home Assistant, MQTT et VictoriaMetrics :{' '}
              <strong>{serverPeriod ? describePeriod(serverPeriod) : 'année civile (aucun choix enregistré)'}</strong>
            </span>
            {!exportsInSync && (
              <button
                type="button"
                onClick={() => persistForExports(preset, customDate)}
                className="px-3 py-1 rounded-lg border border-teal-500 text-teal-700 dark:text-teal-300 hover:bg-teal-50 dark:hover:bg-teal-900/20"
              >
                Appliquer ce choix aux exports
              </button>
            )}
          </div>
        )}

        {/* Preset Selection */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {PRESETS.map((presetKey) => (
            <button
              key={presetKey}
              type="button"
              aria-pressed={preset === presetKey}
              onClick={() => choosePreset(presetKey)}
              className={`p-4 rounded-lg border-2 transition-colors text-left ${
                preset === presetKey
                  ? 'border-teal-500 bg-teal-50 dark:bg-teal-900/20'
                  : 'border-gray-200 dark:border-gray-700 hover:border-teal-300 dark:hover:border-teal-700'
              }`}
            >
              <div className="font-medium text-sm mb-1">{DATE_PRESET_LABELS[presetKey]}</div>
              <div className="text-xs text-gray-500 dark:text-gray-400">
                {DATE_PRESET_DESCRIPTIONS[presetKey]}
              </div>
            </button>
          ))}
        </div>

        {/* Custom Date Selection - Only visible when custom preset is selected */}
        {preset === 'custom' && (
          <div className="p-4 bg-gray-50 dark:bg-gray-800/50 border border-gray-200 dark:border-gray-700 rounded-lg">
            <p className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-3">
              Date de début personnalisée :
            </p>
            <div className="flex flex-wrap items-center gap-4">
              <div className="flex items-center gap-2">
                <label htmlFor={dayId} className="text-sm text-gray-600 dark:text-gray-400">Jour :</label>
                <select
                  id={dayId}
                  value={customDate.day}
                  onChange={(e) => chooseCustomDate({ ...customDate, day: parseInt(e.target.value) })}
                  className="input w-20"
                >
                  {Array.from({ length: maxDayOfMonth(customDate.month) }, (_, i) => i + 1).map(day => (
                    <option key={day} value={day}>{day}</option>
                  ))}
                </select>
              </div>

              <div className="flex items-center gap-2">
                <label htmlFor={monthId} className="text-sm text-gray-600 dark:text-gray-400">Mois :</label>
                <select
                  id={monthId}
                  value={customDate.month}
                  onChange={(e) => chooseCustomDate({ ...customDate, month: parseInt(e.target.value) })}
                  className="input w-40"
                >
                  {MONTH_LABELS.map((label, index) => (
                    <option key={index + 1} value={index + 1}>{label}</option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}

        {/* Preview of current selection */}
        <div className="p-4 bg-teal-50 dark:bg-teal-900/20 border border-teal-200 dark:border-teal-800 rounded-lg">
          <p className="text-sm text-teal-800 dark:text-teal-200 mb-2">
            <strong>Aperçu de la plage actuelle :</strong>
          </p>
          <p className={`text-sm text-teal-700 dark:text-teal-300 ${showTheoreticalEnd ? 'mb-1' : 'mb-3'}`}>
            Du <span className="font-semibold">{formatDisplayDate(start)}</span> au{' '}
            <span className="font-semibold">{formatDisplayDate(end)}</span>{' '}{endLabel}
          </p>
          {showTheoreticalEnd && (
            <p className="text-xs text-teal-600 dark:text-teal-400 mb-3">
              Période complète : jusqu'au {formatDisplayDate(theoreticalEnd)}
            </p>
          )}
          {/* Le simulateur n'existe qu'en mode serveur */}
          {isServerMode && preset === 'tempo' && (
            <p className="text-xs text-teal-600 dark:text-teal-400 border-t border-teal-200 dark:border-teal-700 pt-3">
              💡 <strong>Période recommandée pour le simulateur</strong> : l'Année Tempo (1er septembre → 31 août) est idéale pour comparer les offres tarifaires, car elle correspond à la saison Tempo complète avec ses 22 jours Rouge. Cela permet une comparaison précise des offres EJP, Tempo et autres tarifs saisonniers.
            </p>
          )}
        </div>
      </div>
    </div>
  )
}
