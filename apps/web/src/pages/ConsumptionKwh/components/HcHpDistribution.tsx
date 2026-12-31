import { useState } from 'react'
import { PieChart, Pie, Cell, Tooltip } from 'recharts'
import { Download, Info, Moon, Sun, Calendar } from 'lucide-react'
import { toast } from '@/stores/notificationStore'
import { ModernButton } from './ModernButton'
import { BaseEstimateNotice } from './BaseEstimateNotice'
import { TempoDefaultOffpeakNotice } from './TempoDefaultOffpeakNotice'
import { ZenFlexOffpeakNotice } from './ZenFlexOffpeakNotice'
import { OfferOffpeakNotice } from './OfferOffpeakNotice'
import { hasOffpeakRanges, isBasePricing as isBasePricingOf, isTempoOffpeakFallback, isTempoOption } from '@/utils/offpeakHours'
import { meterOffpeakHours, offerOffpeakRule } from '@/utils/offerOffpeak'
import { isEjpTariff, toEjpExport } from '@/utils/ejp'
import { EjpNotice } from '@/components/EjpNotice'
import { isZenFlexOffer } from '@/utils/zenFlex'
import type { HcHpDistributionProps, HcHpPeriodData } from '../types/consumption.types'

// Dates des périodes = minuit UTC (MED-38) : formatées en UTC pour ne pas glisser d'un jour selon le fuseau
const formatDay = (date: Date) =>
  date.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' })

// Graph colors for tabs - blue shades matching HC theme
const graphColors = ['#60A5FA', '#3B82F6', '#93C5FD', '#2563EB']

// Convert hex to rgba for tab backgrounds
const hexToRgba = (hex: string, alpha: number) => {
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export function HcHpDistribution({ hcHpByYear, selectedPDLDetails, selectedOffer }: HcHpDistributionProps) {
  const [selectedHcHpPeriod, setSelectedHcHpPeriod] = useState(0)

  // Rien à montrer sans données ni plages HC. Un PDL en Base qui a des plages HC garde la répartition,
  // présentée comme une estimation (MED-231, #274, comme en V1). En Base, la mention promet un calcul
  // sur les plages du PDL : il en faut une lisible, sinon ce serait le défaut 22h-6h
  // Offre Zen Flex choisie : grille EDF 13h-18h et 20h-8h, quelles que soient l'option et les plages
  // Enedis du PDL, sans mention d'estimation Base ni de repli Tempo (MED-237)
  const isZenFlex = isZenFlexOffer(selectedOffer)
  // Offre qui impose ses heures creuses (FlexiWatt 2 saisons, week-end) : répartition affichée même sans plage
  // du compteur, avec la règle appliquée pour seule mention (MED-313)
  const offerRule = offerOffpeakRule(selectedOffer)
  // L'offre choisie l'emporte sur l'option du PDL, comme dans les exports (MED-293, #294)
  const isBasePricing = isBasePricingOf(selectedPDLDetails?.pricing_option, selectedOffer)
  const isTempoOffer = isTempoOption(selectedOffer?.offer_type)
  // Tempo sans plage remontée par Enedis ni saisie : 22h-6h, signalé par une mention (MED-236, #274)
  const offpeakHours = meterOffpeakHours(selectedPDLDetails?.offpeak_hours, selectedPDLDetails?.pricing_option, selectedOffer)
  // EJP : heures normales et de pointe du calendrier d'EDF, affichées même sans plage du compteur (issue #299)
  const isEjp = isEjpTariff(selectedPDLDetails?.pricing_option, selectedOffer)
  const isTempoFallback = !offerRule && !isEjp && !isZenFlex && !isTempoOffer && isTempoOffpeakFallback(selectedPDLDetails?.offpeak_hours, selectedPDLDetails?.pricing_option)

  if (hcHpByYear.length === 0 || (!offerRule && !isEjp && (!offpeakHours || (isBasePricing && !hasOffpeakRanges(offpeakHours))))) {
    return null
  }

  const splitLabel = isEjp ? 'EJP' : 'HC/HP'
  const hcLabel = isEjp ? 'Heures normales' : 'Heures Creuses (HC)'
  const hpLabel = isEjp ? 'Heures de pointe' : 'Heures Pleines (HP)'

  const handleExportAll = () => {
    const jsonData = JSON.stringify(isEjp ? toEjpExport(hcHpByYear) : hcHpByYear, null, 2)
    navigator.clipboard.writeText(jsonData)
    toast.success(`Données ${splitLabel} copiées dans le presse-papier`)
  }

  const handleExportPeriod = (yearData: HcHpPeriodData) => {
    const jsonData = JSON.stringify(isEjp ? toEjpExport(yearData) : yearData, null, 2)
    navigator.clipboard.writeText(jsonData)
    toast.success(`Données ${splitLabel} copiées`)
  }

  return (
    <div className="mt-6">
      <h3 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">
        {isEjp ? 'Répartition heures normales / pointe par année' : 'Répartition HC/HP par année'}
      </h3>

      {isEjp && <EjpNotice unknownDays={hcHpByYear[selectedHcHpPeriod]?.unknownDays} />}
      {isBasePricing && <BaseEstimateNotice />}
      {(isTempoFallback || isTempoOffer) && <TempoDefaultOffpeakNotice offerChosen={isTempoOffer} />}
      {isZenFlex && <ZenFlexOffpeakNotice offpeakHours={offpeakHours} />}
      {offerRule && <OfferOffpeakNotice rule={offerRule} meterHours={offpeakHours} isProviderMissing={selectedOffer?.providerName === null} />}

      {/* Tabs and export button - responsive layout */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
        {/* Tabs on the left */}
        <div className="flex gap-2 flex-1 overflow-x-auto overflow-y-hidden py-3 px-2 no-scrollbar">
          {hcHpByYear.map((yearData, index) => {
            const color = graphColors[index % graphColors.length]
            const isActive = selectedHcHpPeriod === index
            const showDetail = hcHpByYear.length < 3

            return (
              <button
                key={yearData.year}
                onClick={() => setSelectedHcHpPeriod(index)}
                className={`flex-1 min-w-[${showDetail ? '140' : '80'}px] px-4 py-2 rounded-lg border-2 transition-all duration-200 ${
                  isActive
                    ? 'shadow-md'
                    : 'text-gray-400 hover:text-gray-200 border-gray-700 hover:border-gray-600'
                }`}
                style={isActive ? {
                  backgroundColor: hexToRgba(color, 0.125),
                  borderColor: color,
                  color: color,
                } : undefined}
              >
                {showDetail ? (
                  <>
                    <span className="text-base font-semibold">
                      {yearData.periodLabel}
                    </span>
                    <span className={`flex items-center justify-center gap-1 text-xs mt-0.5 ${
                      isActive ? 'opacity-70' : 'text-gray-500'
                    }`}>
                      <Calendar size={10} />
                      {formatDay(yearData.startDate)} → {formatDay(yearData.endDate)}
                    </span>
                  </>
                ) : (
                  <span className="text-base font-semibold">
                    {yearData.periodLabel}
                  </span>
                )}
              </button>
            )
          })}
        </div>

        {/* Export button on the right */}
        <ModernButton
          variant="primary"
          size="sm"
          icon={Download}
          iconPosition="left"
          onClick={handleExportAll}
          className="min-w-[130px]"
        >
          Export JSON
        </ModernButton>
      </div>

      {/* Selected Period Chart */}
      {hcHpByYear[selectedHcHpPeriod] && (() => {
        const yearData = hcHpByYear[selectedHcHpPeriod]
        const hcPercentage = yearData.totalKwh > 0 ? (yearData.hcKwh / yearData.totalKwh) * 100 : 0
        const hpPercentage = yearData.totalKwh > 0 ? (yearData.hpKwh / yearData.totalKwh) * 100 : 0

        const pieData = [
          { name: hcLabel, value: yearData.hcKwh, color: 'rgba(96, 165, 250, 0.6)' },  // blue-400 with transparency
          { name: hpLabel, value: yearData.hpKwh, color: 'rgba(251, 146, 60, 0.6)' },  // orange-400 with transparency
        ]

        return (
          <div className="rounded-xl p-6">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <div className="flex gap-1">
                  <Moon className="text-blue-600 dark:text-blue-400" size={18} />
                  <Sun className="text-orange-600 dark:text-orange-400" size={18} />
                </div>
                <h4 className="text-base font-semibold text-gray-900 dark:text-white">
                  {yearData.year}
                </h4>
              </div>
              <button
                onClick={() => handleExportPeriod(yearData)}
                className="flex items-center justify-center w-9 h-9 bg-primary-600 hover:bg-primary-700 text-white rounded-lg transition-colors"
                title="Export période"
              >
                <Download size={16} />
              </button>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {/* Pie Chart - Fixed size to avoid ResponsiveContainer rendering delay */}
              <div className="flex items-center justify-center">
                <PieChart width={280} height={280}>
                  <Pie
                    data={pieData}
                    cx="50%"
                    cy="50%"
                    labelLine={false}
                    label={({ name, percent }: { name?: string; percent?: number }) =>
                      `${(isEjp ? name?.split(' ').pop() : name?.split(' ')[0]) || ''} ${((percent || 0) * 100).toFixed(1)}%`
                    }
                    outerRadius={100}
                    fill="#8884d8"
                    dataKey="value"
                    isAnimationActive={false}
                  >
                    {pieData.map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'rgba(255, 255, 255, 0.95)',
                      border: '1px solid #ccc',
                      borderRadius: '8px',
                    }}
                    formatter={(value: number) => `${value.toLocaleString('fr-FR', { maximumFractionDigits: 2 })} kWh`}
                  />
                </PieChart>
              </div>

              {/* Statistics */}
              <div className="flex flex-col justify-center gap-4">
                {/* Heures Creuses */}
                <div className="bg-blue-50/50 dark:bg-blue-900/20 rounded-lg p-3 border border-blue-200 dark:border-blue-800">
                  <div className="flex items-center justify-between mb-1">
                    <div className="flex items-center gap-1.5">
                      <Moon size={14} className="text-blue-600 dark:text-blue-400" />
                      <p className="text-sm text-blue-700 dark:text-blue-300">{hcLabel}</p>
                    </div>
                    <span className="text-sm font-medium text-blue-600 dark:text-blue-400">
                      {hcPercentage.toFixed(1)}%
                    </span>
                  </div>
                  <p className="text-xl font-bold text-blue-700 dark:text-blue-300">
                    {yearData.hcKwh.toLocaleString('fr-FR', { maximumFractionDigits: 2 })} kWh
                  </p>
                </div>

                {/* Heures Pleines */}
                <div className="bg-orange-50/50 dark:bg-orange-900/20 rounded-lg p-3 border border-orange-200 dark:border-orange-800">
                  <div className="flex items-center justify-between mb-1">
                    <div className="flex items-center gap-1.5">
                      <Sun size={14} className="text-orange-600 dark:text-orange-400" />
                      <p className="text-sm text-orange-700 dark:text-orange-300">{hpLabel}</p>
                    </div>
                    <span className="text-sm font-medium text-orange-600 dark:text-orange-400">
                      {hpPercentage.toFixed(1)}%
                    </span>
                  </div>
                  <p className="text-xl font-bold text-orange-700 dark:text-orange-300">
                    {yearData.hpKwh.toLocaleString('fr-FR', { maximumFractionDigits: 2 })} kWh
                  </p>
                </div>
              </div>
            </div>

            {/* Info message */}
            <div className="mt-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
              <div className="flex items-start gap-2">
                <Info className="text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" size={16} />
                <p className="text-xs text-blue-800 dark:text-blue-300">
                  Le total {splitLabel} peut différer légèrement de la "Consommation par années".
                  Cette différence est due à une simulation basée sur {isEjp ? 'le calendrier EJP' : 'les plages horaires HC/HP'},
                  car Enedis ne fournit pas ces données détaillées.
                  Enedis transmet les données par paliers de 30 minutes : quand le changement de période tarifaire
                  intervient au milieu d'un intervalle, celui-ci est réparti au prorata des minutes.
                  C'est la <strong>Consommation par années</strong> qui est la plus précise et qui sera facturée par votre fournisseur.
                </p>
              </div>
            </div>
          </div>
        )
      })()}
    </div>
  )
}
