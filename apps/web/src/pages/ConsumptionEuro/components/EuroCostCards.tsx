import { Euro, TrendingDown, TrendingUp, Zap, Moon, Sun, Calendar, Download } from 'lucide-react'
import { toast } from '@/stores/notificationStore'
import type { YearlyCost, SelectedOfferWithProvider } from '../types/euro.types'

interface EuroCostCardsProps {
  yearlyCosts: YearlyCost[]
  selectedOffer: SelectedOfferWithProvider | null
  isLoading: boolean
}

// Format currency
const formatCurrency = (value: number): string => {
  return new Intl.NumberFormat('fr-FR', {
    style: 'currency',
    currency: 'EUR',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  }).format(value)
}

// Format kWh
const formatKwh = (value: number): string => {
  if (value >= 1000) {
    return `${(value / 1000).toFixed(1)} MWh`
  }
  return `${Math.round(value)} kWh`
}

// Jours couverts par la moyenne mensuelle (MED-127) : « 1 jour » au singulier, et l'équivalent en mois
// seulement à partir d'un mois couvert (sous un mois, « (0 mois) » ou « (0,2 mois) » n'apprend rien)
const MONTH_DAYS = 365.25 / 12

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
const formatCoverage = (days: number): string => {
  const label = `Sur ${days} ${days > 1 ? 'jours' : 'jour'}`
  if (days < MONTH_DAYS) return label
  return `${label} (${(days / MONTH_DAYS).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} mois)`
}

export function EuroCostCards({ yearlyCosts, selectedOffer, isLoading }: EuroCostCardsProps) {
  const handleExportAll = () => {
    const exportData = {
      offer: selectedOffer,
      yearlyCosts: yearlyCosts.map(year => ({
        year: year.year,
        periodLabel: year.periodLabel,
        totalCost: year.totalCost,
        days: year.days,
        avgDailyCost: year.avgDailyCost,
        avgMonthlyCost: year.avgMonthlyCost,
        consumptionCost: year.consumptionCost,
        subscriptionCost: year.subscriptionCost,
        hcCost: year.hcCost,
        hpCost: year.hpCost,
        totalKwh: year.totalKwh,
        hcKwh: year.hcKwh,
        hpKwh: year.hpKwh,
        // Tempo (MED-273) : jours sans couleur, exclus des totaux ci-dessus
        ...(year.tempoUncoloredDays !== undefined ? {
          tempoUncoloredDays: year.tempoUncoloredDays,
          tempoUncoloredFirstDay: year.tempoUncoloredFirstDay,
          tempoUncoloredLastDay: year.tempoUncoloredLastDay
        } : {})
      }))
    }
    const jsonData = JSON.stringify(exportData, null, 2)
    navigator.clipboard.writeText(jsonData)
    toast.success('Données coûts annuels copiées dans le presse-papier')
  }

  if (isLoading) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 animate-pulse">
        {[...Array(4)].map((_, i) => (
          <div key={i} className="bg-gray-100 dark:bg-gray-700 rounded-xl h-32" />
        ))}
      </div>
    )
  }

  if (!selectedOffer || yearlyCosts.length === 0) {
    return null
  }

  const currentYear = yearlyCosts[0]
  const previousYear = yearlyCosts[1]
  const tempoUncoloredLines = [
    tempoUncoloredText(currentYear, 'Période courante'),
    previousYear ? tempoUncoloredText(previousYear, 'Période précédente') : null,
  ].filter((line): line is string => line !== null)

  // Évolution face à la période précédente, au coût moyen par jour couvert (MED-38) : une période entamée
  // (Tempo, calendaire, date personnalisée) se compare à durée égale ; à jours égaux, même résultat qu'au total
  const yoyChange = previousYear && previousYear.avgDailyCost > 0
    ? ((currentYear.avgDailyCost - previousYear.avgDailyCost) / previousYear.avgDailyCost) * 100
    : null

  // Calculate HC percentage
  const hcPercent = currentYear.totalKwh > 0
    ? (currentYear.hcKwh / currentYear.totalKwh) * 100
    : 0

  return (
    <div className="space-y-4">
      {/* Header with export button */}
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold text-gray-900 dark:text-white">
          Coûts annuels
        </h3>
        <button
          onClick={handleExportAll}
          className="flex items-center justify-center gap-2 min-w-[120px] px-3 py-2 text-sm font-semibold bg-primary-600 hover:bg-primary-700 text-white rounded-lg transition-colors"
        >
          <Download size={16} />
          <span>Export JSON</span>
        </button>
      </div>

      {/* Zen Flex (MED-33) : jours sans calendrier EDF, facturés au prix Éco */}
      {(currentYear.zenFlexUnknownDays ?? 0) > 0 && (
        <div className="p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg text-xs text-amber-800 dark:text-amber-200">
          {currentYear.zenFlexUnknownDays} {currentYear.zenFlexUnknownDays === 1 ? 'jour' : 'jours'} sans calendrier Zen Flex, {currentYear.zenFlexUnknownDays === 1 ? 'compté' : 'comptés'} en Éco (calendrier publié par EDF depuis le 1er novembre 2023).
        </div>
      )}

      {/* Tempo (MED-273) : jours sans couleur, non chiffrables, exclus des euros ET des kWh de la page */}
      {tempoUncoloredLines.length > 0 && (
        <div className="p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg text-xs text-amber-800 dark:text-amber-200 space-y-1">
          {tempoUncoloredLines.map(line => <p key={line}>{line}</p>)}
          <p>
            Sans couleur connue, leur prix ne peut pas être calculé : les kWh de cette page peuvent donc être inférieurs à ceux de la page Consommation kWh.
          </p>
        </div>
      )}

      {/* Stats Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Total Cost Card */}
        <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-4 border-2 border-emerald-500 shadow-sm hover:shadow-md transition-all duration-200">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-gray-600 dark:text-gray-300">Coût total de la période</span>
            <Euro className="text-emerald-500" size={18} />
          </div>
          <div className="text-2xl font-bold text-gray-900 dark:text-white">
            {formatCurrency(currentYear.totalCost)}
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-1">
            {currentYear.periodLabel}
          </div>
          {yoyChange !== null && (
            <div className={`flex items-center gap-1.5 mt-2 text-sm`}>
              {yoyChange > 0 ? (
                <TrendingUp size={14} className="text-red-500" />
              ) : (
                <TrendingDown size={14} className="text-emerald-500" />
              )}
              <span className={`font-medium ${yoyChange > 0 ? 'text-red-600 dark:text-red-400' : 'text-emerald-600 dark:text-emerald-400'}`}>
                {yoyChange > 0 ? '+' : ''}{yoyChange.toFixed(1)}%
              </span>
              <span className="text-gray-500 dark:text-gray-400">par jour vs période précédente</span>
            </div>
          )}
        </div>

        {/* Average Monthly Cost */}
        <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-4 border-2 border-blue-500 shadow-sm hover:shadow-md transition-all duration-200">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-gray-600 dark:text-gray-300">Coût Moyen Mensuel</span>
            <Calendar className="text-blue-500" size={18} />
          </div>
          <div className="text-2xl font-bold text-gray-900 dark:text-white">
            {formatCurrency(currentYear.avgMonthlyCost)}
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-1">
            {formatCoverage(currentYear.days)}
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-2">
            ≈ {formatCurrency(currentYear.avgDailyCost)}/jour
          </div>
          {currentYear.days >= 300 && (
            <div className="text-xs text-gray-500 dark:text-gray-400 mt-1">
              Mensualisé en 11 prélèvements : ≈ {formatCurrency((currentYear.avgDailyCost * 365.25) / 11)}
            </div>
          )}
        </div>

        {/* Consumption Cost Breakdown */}
        <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-4 border-2 border-amber-500 shadow-sm hover:shadow-md transition-all duration-200">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-gray-600 dark:text-gray-300">Consommation</span>
            <Zap className="text-amber-500" size={18} />
          </div>
          <div className="text-2xl font-bold text-gray-900 dark:text-white">
            {formatCurrency(currentYear.consumptionCost)}
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-1">
            {formatKwh(currentYear.totalKwh)} consommés
          </div>
          <div className="text-xs text-gray-500 dark:text-gray-400 mt-2">
            Abonnement: {formatCurrency(currentYear.subscriptionCost)}
          </div>
        </div>

        {/* HC/HP Split */}
        <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-4 border-2 border-purple-500 shadow-sm hover:shadow-md transition-all duration-200">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-gray-600 dark:text-gray-300">Répartition HC/HP</span>
            <div className="flex gap-1">
              <Moon className="text-purple-500" size={14} />
              <Sun className="text-purple-500" size={14} />
            </div>
          </div>
          <div className="text-2xl font-bold text-gray-900 dark:text-white">
            {hcPercent.toFixed(0)}% HC
          </div>
          <div className="flex gap-2 mt-2">
            <div className="flex-1">
              <div className="text-xs text-gray-500 dark:text-gray-400">Heures Creuses</div>
              <div className="text-sm font-semibold text-gray-700 dark:text-gray-200">
                {formatCurrency(currentYear.hcCost)}
              </div>
            </div>
            <div className="flex-1">
              <div className="text-xs text-gray-500 dark:text-gray-400">Heures Pleines</div>
              <div className="text-sm font-semibold text-gray-700 dark:text-gray-200">
                {formatCurrency(currentYear.hpCost)}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Previous year comparison */}
      {previousYear && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mt-4">
          <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-3 border-2 border-gray-300 dark:border-gray-600 shadow-sm">
            <div className="text-xs text-gray-500 dark:text-gray-400 mb-1">{previousYear.periodLabel}</div>
            <div className="text-lg font-semibold text-gray-900 dark:text-gray-100">
              {formatCurrency(previousYear.totalCost)}
            </div>
            <div className="text-xs text-gray-500 dark:text-gray-400">
              {formatKwh(previousYear.totalKwh)}
            </div>
          </div>
          <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-3 border-2 border-gray-300 dark:border-gray-600 shadow-sm">
            <div className="text-xs text-gray-500 dark:text-gray-400 mb-1">Économie/Surcoût</div>
            <div className={`text-lg font-semibold ${currentYear.totalCost > previousYear.totalCost ? 'text-red-600 dark:text-red-400' : 'text-green-600 dark:text-green-400'}`}>
              {currentYear.totalCost > previousYear.totalCost ? '+' : ''}{formatCurrency(currentYear.totalCost - previousYear.totalCost)}
            </div>
            <div className="text-xs text-gray-500 dark:text-gray-400">
              Par rapport à l'année précédente
            </div>
          </div>
          <div className="bg-gray-50 dark:bg-gray-800/80 rounded-xl p-3 border-2 border-gray-300 dark:border-gray-600 shadow-sm">
            <div className="text-xs text-gray-500 dark:text-gray-400 mb-1">Variation Consommation</div>
            <div className={`text-lg font-semibold ${currentYear.totalKwh > previousYear.totalKwh ? 'text-amber-600 dark:text-amber-400' : 'text-green-600 dark:text-green-400'}`}>
              {currentYear.totalKwh > previousYear.totalKwh ? '+' : ''}{((currentYear.totalKwh - previousYear.totalKwh) / previousYear.totalKwh * 100).toFixed(1)}%
            </div>
            <div className="text-xs text-gray-500 dark:text-gray-400">
              {formatKwh(Math.abs(currentYear.totalKwh - previousYear.totalKwh))} {currentYear.totalKwh > previousYear.totalKwh ? 'de plus' : 'de moins'}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
