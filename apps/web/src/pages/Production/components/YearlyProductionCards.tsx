import { Download, TrendingUp, TrendingDown, Zap } from 'lucide-react'
import { toast } from '@/stores/notificationStore'
import { getIntervalLength, getReadings, getUnit, readingEnergyWh } from '@/utils/enedisMeasure'
import { isDayInRange } from '@/utils/historyRange'

interface YearlyProductionCardsProps {
  chartData: {
    byYear: any[]
    unit?: string
  }
  productionData: any
}

// Card colors - dark background with colored borders (matching screenshot style)
const cardColors = [
  {
    border: 'border-emerald-500',
    title: 'text-emerald-400',
    value: 'text-white',
    subtitle: 'text-gray-400',
    icon: 'text-emerald-400',
  },
  {
    border: 'border-blue-500',
    title: 'text-blue-400',
    value: 'text-white',
    subtitle: 'text-gray-400',
    icon: 'text-blue-400',
  },
  {
    border: 'border-purple-500',
    title: 'text-purple-400',
    value: 'text-white',
    subtitle: 'text-gray-400',
    icon: 'text-purple-400',
  },
  {
    border: 'border-amber-500',
    title: 'text-amber-400',
    value: 'text-white',
    subtitle: 'text-gray-400',
    icon: 'text-amber-400',
  },
]

export function YearlyProductionCards({ chartData, productionData }: YearlyProductionCardsProps) {
  const handleExportYear = (yearData: any) => {
    const intervalLength = getIntervalLength(productionData) || 'P1D'
    // Mesure quotidienne : énergie en Wh, jamais multipliée par le pas (MED-24)
    const unit = getUnit(productionData) || 'Wh'

    const startDateFormatted = yearData.startDate.toLocaleDateString('fr-FR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric'
    })
    const endDateFormatted = yearData.endDate.toLocaleDateString('fr-FR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric'
    })

    // Relevés de l'année, chacun converti en Wh à son propre pas (MED-24)
    const yearReadings = getReadings(productionData).filter((reading) => {
      const date = reading.date?.split('T')[0] || reading.date
      // Relevés de la PÉRIODE (glissante ou selon le preset, MED-38), pas de l'année civile du libellé
      return date && isDayInRange(date, yearData.startDate, yearData.endDate)
    }).map((reading) => ({
      date: reading.date?.split('T')[0] || reading.date,
      value_raw: reading.value,
      interval_length: reading.interval_length ?? intervalLength,
      value_wh: readingEnergyWh(reading, unit, intervalLength)
    }))

    const jsonData = JSON.stringify({
      year: yearData.year,
      startDate: startDateFormatted,
      endDate: endDateFormatted,
      production_kwh: (yearData.production / 1000),
      production_wh: yearData.production,
      unit_raw: unit,
      interval_length: intervalLength,
      interval_readings: yearReadings,
      total_readings: yearReadings.length
    }, null, 2)

    navigator.clipboard.writeText(jsonData)
    toast.success(`Données ${startDateFormatted} - ${endDateFormatted} copiées (${yearReadings.length} lectures)`)
  }

  const handleExportAll = () => {
    const jsonData = JSON.stringify(chartData.byYear, null, 2)
    navigator.clipboard.writeText(jsonData)
    toast.success('Données copiées dans le presse-papier')
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-lg font-semibold text-gray-900 dark:text-white">
          Production par année
        </h3>
        <button
          onClick={handleExportAll}
          className="flex items-center justify-center gap-2 min-w-[120px] px-3 py-2 text-sm font-semibold bg-primary-600 hover:bg-primary-700 text-white rounded-lg transition-colors"
        >
          <Download size={16} />
          <span>Export JSON</span>
        </button>
      </div>

      <div className="overflow-x-auto pb-2">
        <div className={`grid gap-3 grid-cols-1 sm:grid-cols-2 ${
          chartData.byYear.length === 3
            ? 'lg:grid-cols-3'
            : chartData.byYear.length >= 4
              ? 'lg:grid-cols-3 xl:grid-cols-4'
              : 'lg:grid-cols-2'
        }`}>
          {chartData.byYear.map((yearData, index) => {
            const colors = cardColors[index % cardColors.length]
            const startDateFormatted = yearData.startDate.toLocaleDateString('fr-FR', {
              day: '2-digit',
              month: '2-digit',
              year: 'numeric'
            })
            const endDateFormatted = yearData.endDate.toLocaleDateString('fr-FR', {
              day: '2-digit',
              month: '2-digit',
              year: 'numeric'
            })

            // Évolution face à la même plage un an avant (MED-38) : une période entamée se compare à durée égale.
            // Rien pour la période la plus ancienne, dont la plage N-1 précède l'historique.
            const isOldest = index === chartData.byYear.length - 1
            const previousProduction = isOldest ? 0 : (yearData.previousProduction ?? 0)
            const yoyChange = previousProduction > 0
              ? ((yearData.production - previousProduction) / previousProduction) * 100
              : null

            return (
              <div
                key={yearData.year}
                className={`bg-gray-50 dark:bg-gray-800/80 rounded-xl p-4 border-2 ${colors.border} shadow-sm hover:shadow-md transition-all duration-200`}
              >
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Zap size={18} className={colors.icon} />
                      <p className={`text-lg font-bold text-gray-900 dark:${colors.title}`}>
                        12 mois ({yearData.startDate.getFullYear()}-{yearData.endDate.getFullYear()})
                      </p>
                    </div>
                    <button
                      onClick={() => handleExportYear(yearData)}
                      className="p-1.5 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 transition-colors"
                    >
                      <Download size={14} />
                    </button>
                  </div>

                  <p className={`text-xs flex items-center gap-1 text-gray-500 dark:${colors.subtitle}`}>
                    <span>📅</span> {startDateFormatted} → {endDateFormatted}
                  </p>

                  <div className="mt-2">
                    <p className={`text-2xl font-bold text-gray-900 dark:${colors.value}`}>
                      {(yearData.production / 1000).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} kWh
                    </p>
                  </div>

                  {/* Year-over-year comparison */}
                  {yoyChange !== null && (
                    <div className="flex items-center gap-1.5 text-sm">
                      {yoyChange >= 0 ? (
                        <TrendingUp size={14} className="text-emerald-500" />
                      ) : (
                        <TrendingDown size={14} className="text-red-500" />
                      )}
                      <span className={`font-medium ${
                        yoyChange >= 0
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : 'text-red-600 dark:text-red-400'
                      }`}>
                        {yoyChange >= 0 ? '+' : ''}{yoyChange.toFixed(1)}%
                      </span>
                      <span className="text-gray-500 dark:text-gray-400">
                        vs année précédente
                      </span>
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
