import React, { useState } from 'react'
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer, ReferenceArea } from 'recharts'
import { Download, ZoomOut, Calendar } from 'lucide-react'
import { toast } from '@/stores/notificationStore'
import { ModernButton } from './ModernButton'
import { BaseEstimateNotice } from './BaseEstimateNotice'
import { TempoDefaultOffpeakNotice } from './TempoDefaultOffpeakNotice'
import { ZenFlexOffpeakNotice } from './ZenFlexOffpeakNotice'
import { OfferOffpeakNotice } from './OfferOffpeakNotice'
import { hasOffpeakRanges, isBasePricing as isBasePricingOf, isTempoOffpeakFallback, isTempoOption } from '@/utils/offpeakHours'
import { meterOffpeakHours, offerOffpeakRule, type OfferWithProvider } from '@/utils/offerOffpeak'
import { isEjpTariff, mergeEjpUnknownDays, toEjpExport, type EjpUnknownDays } from '@/utils/ejp'
import { EjpNotice } from '@/components/EjpNotice'
import { isZenFlexOffer } from '@/utils/zenFlex'

// Dates des périodes = minuit UTC (MED-38) : formatées en UTC pour ne pas glisser d'un jour selon le fuseau
const formatDay = (date: Date) =>
  date.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' })

interface MonthlyData {
  month: string
  /** Mois calendaire YYYY-MM (facultatif : à défaut, le rang dans le tableau fait foi) */
  monthKey?: string
  hcKwh: number
  hpKwh: number
  totalKwh: number
}

interface YearData {
  year: string
  startDate: Date
  endDate: Date
  months: MonthlyData[]
  /** PDL en EJP : jours absents du calendrier, exclus des kWh */
  unknownDays?: EjpUnknownDays
  dataAvailable?: number
  totalDays?: number
}

interface MonthlyHcHpProps {
  monthlyHcHpByYear: YearData[]
  selectedPDLDetails: any
  /** Offre choisie pour le PDL : elle peut imposer ses heures creuses (Zen Flex MED-237, week-end et saisons MED-313) */
  selectedOffer?: OfferWithProvider | null
  isDarkMode: boolean
}

// Graph colors for tabs - matching the HC bars in the chart
const graphColors = ['#3B82F6', '#93C5FD', '#60A5FA', '#2563EB']

// Convert hex to rgba for tab backgrounds
const hexToRgba = (hex: string, alpha: number) => {
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export function MonthlyHcHp({ monthlyHcHpByYear, selectedPDLDetails, selectedOffer, isDarkMode }: MonthlyHcHpProps) {
  // Track selected years with a Set (allows multiple selections)
  // Default to the most recent year (find the highest year value)
  const [selectedYears, setSelectedYears] = useState<Set<number>>(() => {
    if (monthlyHcHpByYear.length === 0) return new Set([0])

    // Find index of the most recent year (highest year number)
    const mostRecentOf = (indexes: number[]) => indexes.reduce((maxIdx, currentIdx) =>
      parseInt(monthlyHcHpByYear[currentIdx].year) > parseInt(monthlyHcHpByYear[maxIdx].year) ? currentIdx : maxIdx
    , indexes[0])
    // Fenêtre complète la plus récente d'abord : la période en cours d'un preset à date de début (MED-38) n'a que
    // quelques mois, elle reste sélectionnable
    const all = monthlyHcHpByYear.map((_, idx) => idx)
    const complete = all.filter(idx => (monthlyHcHpByYear[idx].totalDays ?? 365) >= 365)

    return new Set([mostRecentOf(complete.length > 0 ? complete : all)])
  })

  // Zoom state
  const [refAreaLeft, setRefAreaLeft] = useState<string>('')
  const [refAreaRight, setRefAreaRight] = useState<string>('')
  const [zoomDomain, setZoomDomain] = useState<{ left: number; right: number } | null>(null)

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

  if (monthlyHcHpByYear.length === 0 || (!offerRule && !isEjp && (!offpeakHours || (isBasePricing && !hasOffpeakRanges(offpeakHours))))) {
    return null
  }

  const toggleYearSelection = (index: number) => {
    const newSelection = new Set(selectedYears)
    if (newSelection.has(index)) {
      // Don't allow deselecting the last selected year
      if (newSelection.size > 1) {
        newSelection.delete(index)
      }
    } else {
      newSelection.add(index)
    }
    setSelectedYears(newSelection)
  }

  const handleExport = () => {
    const selectedData = Array.from(selectedYears)
      .map(index => monthlyHcHpByYear[index])
      .sort((a, b) => a.year.localeCompare(b.year)) // Sort by year ascending
    const jsonData = JSON.stringify(isEjp ? toEjpExport(selectedData) : selectedData, null, 2)
    navigator.clipboard.writeText(jsonData)
    const yearLabels = selectedData.map(d => d.year).join(', ')
    toast.success(`Données ${isEjp ? 'EJP' : 'HC/HP'} de ${yearLabels} copiées dans le presse-papier`)
  }

  const zoomOut = () => {
    setZoomDomain(null)
    setRefAreaLeft('')
    setRefAreaRight('')
  }

  const zoom = () => {
    if (!refAreaLeft || !refAreaRight) return

    // Get indices
    let left = chartData.findIndex(item => item.month === refAreaLeft)
    let right = chartData.findIndex(item => item.month === refAreaRight)

    if (left === right || left === -1 || right === -1) {
      setRefAreaLeft('')
      setRefAreaRight('')
      return
    }

    // Swap if needed
    if (left > right) [left, right] = [right, left]

    setZoomDomain({ left, right })
    setRefAreaLeft('')
    setRefAreaRight('')
  }

  // Prepare chart data with all selected years
  // Chaque fenêtre est un an glissant (ex. nov. 2025 → nov. 2026) : l'axe suit ses mois dans l'ordre
  // chronologique, chaque mois garde son année (deux novembre ne se confondent plus, issue #216), et
  // plusieurs fenêtres se comparent par rang de mois depuis leur début (1er mois face au 1er mois).
  const chartData = (() => {
    const selectedYearsData = Array.from(selectedYears)
      .map(index => monthlyHcHpByYear[index])
      .sort((a, b) => a.year.localeCompare(b.year)) // Sort by year ascending (2024 before 2025)

    // Rang d'un mois dans sa fenêtre : écart en mois depuis startDate (minuit UTC), ou position dans le tableau
    const rankOf = (yearData: YearData, monthData: MonthlyData, position: number) => {
      const match = monthData.monthKey?.match(/^(\d{4})-(\d{2})$/)
      if (!match) return position
      const start = new Date(yearData.startDate)
      return (Number(match[1]) - start.getUTCFullYear()) * 12 + (Number(match[2]) - 1 - start.getUTCMonth())
    }

    const rows = new Map<number, Record<string, any>>()
    // Libellé de l'axe : celui de la fenêtre la plus récente qui a ce rang (parcours du plus récent au plus ancien)
    ;[...selectedYearsData].reverse().forEach((yearData) => {
      yearData.months.forEach((monthData, position) => {
        const rank = rankOf(yearData, monthData, position)
        if (!rows.has(rank)) rows.set(rank, { month: monthData.month })
        const entry = rows.get(rank)!
        entry[`hc_${yearData.year}`] = monthData.hcKwh
        entry[`hp_${yearData.year}`] = monthData.hpKwh
        // Mois réel de CETTE fenêtre à ce rang (l'axe porte celui de la plus récente) : lu par l'infobulle
        entry[`label_${yearData.year}`] = monthData.month
      })
    })

    return Array.from(rows.entries())
      .sort(([a], [b]) => a - b)
      .map(([, row]) => row)
  })()

  const selectedYearsData = Array.from(selectedYears)
    .map(index => monthlyHcHpByYear[index])
    .sort((a, b) => a.year.localeCompare(b.year)) // Sort by year ascending for display

  // Get display data based on zoom
  const displayData = zoomDomain
    ? chartData.slice(zoomDomain.left, zoomDomain.right + 1)
    : chartData

  return (
    <div className="mt-8">
      <h3 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">
        {isEjp ? 'Consommation heures normales / pointe par mois' : 'Consommation HC/HP par mois'}
      </h3>

      {isEjp && <EjpNotice unknownDays={mergeEjpUnknownDays(selectedYearsData.map(year => year.unknownDays))} />}
      {isBasePricing && <BaseEstimateNotice />}
      {(isTempoFallback || isTempoOffer) && <TempoDefaultOffpeakNotice offerChosen={isTempoOffer} />}
      {isZenFlex && <ZenFlexOffpeakNotice offpeakHours={offpeakHours} />}
      {offerRule && <OfferOffpeakNotice rule={offerRule} meterHours={offpeakHours} isProviderMissing={selectedOffer?.providerName === null} />}

      {/* Tabs and buttons - responsive layout */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
        {/* Tabs on the left - Allow multiple selection */}
        <div className="flex gap-2 flex-1 overflow-x-auto overflow-y-hidden py-3 px-2 no-scrollbar">
          {monthlyHcHpByYear.map((yearData, idx) => {
            const isSelected = selectedYears.has(idx)
            const color = graphColors[idx % graphColors.length]
            const showDetail = monthlyHcHpByYear.length < 3
            return (
              <button
                key={yearData.year}
                onClick={() => toggleYearSelection(idx)}
                className={`flex-1 min-w-[${showDetail ? '140' : '80'}px] px-4 py-2 rounded-lg border-2 transition-all duration-200 ${
                  isSelected
                    ? 'shadow-md'
                    : 'text-gray-400 hover:text-gray-200 border-gray-700 hover:border-gray-600'
                }`}
                style={isSelected ? {
                  backgroundColor: hexToRgba(color, 0.125),
                  borderColor: color,
                  color: color,
                } : undefined}
              >
                {showDetail ? (
                  <>
                    {/* Libellé de période d'analysisPeriodBlocks (MED-207), la plage dit si la période est entamée */}
                    <span className="text-base font-semibold">{yearData.year}</span>
                    <span className={`flex items-center justify-center gap-1 text-xs mt-0.5 ${
                      isSelected ? 'opacity-70' : 'text-gray-500'
                    }`}>
                      <Calendar size={10} />
                      {formatDay(yearData.startDate)} → {formatDay(yearData.endDate)}
                    </span>
                  </>
                ) : (
                  <span className="text-base font-semibold">{yearData.year}</span>
                )}
              </button>
            )
          })}
        </div>

        {/* Action buttons on the right */}
        <div className="flex gap-2">
          {zoomDomain && (
            <ModernButton
              variant="primary"
              size="sm"
              icon={ZoomOut}
              iconPosition="left"
              onClick={zoomOut}
              title="Réinitialiser le zoom"
              className="bg-gradient-to-r from-purple-500 to-pink-600 hover:from-purple-600 hover:to-pink-700"
            >
              Réinitialiser
            </ModernButton>
          )}
          <ModernButton
            variant="primary"
            size="sm"
            icon={Download}
            iconPosition="left"
            onClick={handleExport}
            className="min-w-[130px]"
          >
            Export JSON
          </ModernButton>
        </div>
      </div>

      {/* Display selected years chart */}
      <div className="bg-gradient-to-br from-indigo-50 to-cyan-100 dark:from-indigo-900/20 dark:to-cyan-900/20 rounded-xl p-6 border border-indigo-200 dark:border-indigo-800">
        {/* Show data availability warnings for selected years */}
        {selectedYearsData.some(year => year.dataAvailable !== undefined && year.dataAvailable < 350) && (
          <div className="mb-4 space-y-2">
            {selectedYearsData
              .filter(year => year.dataAvailable !== undefined && year.dataAvailable < 350)
              .map(year => (
                <div key={year.year} className="p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg">
                  <p className="text-sm text-amber-800 dark:text-amber-200">
                    <strong>⚠️ {year.year} - Données partielles :</strong> {year.dataAvailable} jours de données disponibles sur 365 jours pour cette période glissante.
                    {year.dataAvailable! < 100 && ' Les valeurs affichées peuvent être significativement incomplètes.'}
                  </p>
                </div>
              ))
            }
          </div>
        )}

        <ResponsiveContainer width="100%" height={400}>
          <BarChart
            data={displayData}
            onMouseDown={(e) => e && e.activeLabel && setRefAreaLeft(String(e.activeLabel))}
            onMouseMove={(e) => refAreaLeft && e && e.activeLabel && setRefAreaRight(String(e.activeLabel))}
            onMouseUp={zoom}
          >
            <CartesianGrid strokeDasharray="3 3" stroke="#9CA3AF" opacity={0.3} />
            <XAxis
              dataKey="month"
              stroke={isDarkMode ? "#FFFFFF" : "#6B7280"}
              tick={{ fill: isDarkMode ? '#FFFFFF' : '#6B7280', fontSize: 12 }}
            />
            <YAxis
              stroke={isDarkMode ? "#FFFFFF" : "#6B7280"}
              tick={{ fill: isDarkMode ? '#FFFFFF' : '#6B7280', fontSize: 12 }}
              label={{ value: 'Consommation (kWh)', angle: -90, position: 'insideLeft', fill: isDarkMode ? '#FFFFFF' : '#6B7280' }}
            />
            <Tooltip
              cursor={{ fill: 'rgba(59, 130, 246, 0.15)' }}
              contentStyle={{
                backgroundColor: '#1F2937',
                border: '1px solid #374151',
                borderRadius: '8px',
                color: '#F9FAFB'
              }}
              formatter={(value: number, _name: string, item: any) => {
                const text = value.toLocaleString('fr-FR', { maximumFractionDigits: 2 }) + ' kWh'
                // Plusieurs fenêtres : chaque série dit son vrai mois (l'axe n'affiche que celui de la plus récente)
                if (selectedYearsData.length < 2) return text
                const year = String(item?.dataKey ?? '').replace(/^h[cp]_/, '')
                const monthLabel = item?.payload?.[`label_${year}`]
                return monthLabel ? `${text} (${monthLabel})` : text
              }}
            />
            <Legend />
            {/* Dynamically create bars for each selected year */}
            {selectedYearsData.map((yearData) => {
              // Couleur alignée avec l'onglet (index direct, pas inversé)
              const tabIndex = monthlyHcHpByYear.findIndex(y => y.year === yearData.year)

              // Couleurs HC et HP pour chaque année avec transparence
              const hcColors = [
                'rgba(59, 130, 246, 0.7)',   // blue
                'rgba(147, 197, 253, 0.7)',  // light blue
                'rgba(96, 165, 250, 0.7)',   // sky blue
                'rgba(37, 99, 235, 0.7)'     // dark blue
              ]
              const hpColors = [
                'rgba(249, 115, 22, 0.7)',   // orange
                'rgba(253, 186, 116, 0.7)',  // light orange
                'rgba(251, 146, 60, 0.7)',   // amber
                'rgba(234, 88, 12, 0.7)'     // dark orange
              ]

              return (
                <React.Fragment key={yearData.year}>
                  <Bar
                    dataKey={`hc_${yearData.year}`}
                    name={`${isEjp ? 'Normales' : 'HC'} ${yearData.year}`}
                    fill={hcColors[tabIndex % hcColors.length]}
                  />
                  <Bar
                    dataKey={`hp_${yearData.year}`}
                    name={`${isEjp ? 'Pointe' : 'HP'} ${yearData.year}`}
                    fill={hpColors[tabIndex % hpColors.length]}
                  />
                </React.Fragment>
              )
            })}

            {/* Selection area for zooming */}
            {refAreaLeft && refAreaRight && (
              <ReferenceArea
                x1={refAreaLeft}
                x2={refAreaRight}
                strokeOpacity={0.3}
                fill={isDarkMode ? "#6366f1" : "#818cf8"}
                fillOpacity={0.3}
              />
            )}
          </BarChart>
        </ResponsiveContainer>

        {/* Zoom instruction */}
        {!zoomDomain && (
          <p className="text-xs text-gray-500 dark:text-gray-400 mt-2 text-center">
            💡 Cliquez et glissez sur le graphique pour zoomer sur une période
          </p>
        )}
      </div>
    </div>
  )
}
