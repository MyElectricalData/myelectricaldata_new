import { useState, useEffect, useMemo, useRef } from 'react'
import { Zap, TrendingUp, BarChart3, Database, ArrowRight, LineChart } from 'lucide-react'
import { usePdlStore } from '@/stores/pdlStore'
import { useDataFetchStore } from '@/stores/dataFetchStore'
import { logger } from '@/utils/logger'
import { getIntervalLengths, getReadings } from '@/utils/enedisMeasure'
import { LoadingOverlay } from '@/components/LoadingOverlay'
import { LoadingPlaceholder } from '@/components/LoadingPlaceholder'
import { AnimatedSection } from '@/components/AnimatedSection'
import { useIsDemo } from '@/hooks/useIsDemo'
import { useUnifiedDataFetch } from '@/hooks/useUnifiedDataFetch'
import { useDatePreferencesStore, DATE_PRESET_LABELS, MONTH_LABELS } from '@/stores/datePreferencesStore'

// Import custom hooks
import { useConsumptionData } from './hooks/useConsumptionData'
import { useConsumptionFetch } from './hooks/useConsumptionFetch'
import { useConsumptionCalcs } from './hooks/useConsumptionCalcs'

// Import components
import { InfoBlock } from './components/InfoBlock'
import { YearlyConsumption } from './components/YearlyConsumption'
import { HcHpDistribution } from './components/HcHpDistribution'
import { YearlyStatCards } from './components/YearlyStatCards'
import { AnnualCurve } from './components/AnnualCurve'
import { DetailedCurve } from '@/components/DetailedCurve'
import { MonthlyHcHp } from './components/MonthlyHcHp'
import { PowerPeaks } from './components/PowerPeaks'
import { useAllPdls } from '@/hooks/useAllPdls'
import { useKwhOffpeak } from './hooks/useKwhOffpeak'

// Renamed from Consumption to ConsumptionKwh
export default function ConsumptionKwh() {
  const { selectedPdl: selectedPDL, setSelectedPdl: setSelectedPDL } = usePdlStore()
  const { setIsLoading } = useDataFetchStore()
  const isDemo = useIsDemo()
  const { preset, customDate } = useDatePreferencesStore()
  const demoAutoFetchDone = useRef(false)
  const lastAutoFetchPDL = useRef<string | null>(null)

  // Get PDL list for unified fetch - with short staleTime to ensure provider changes are reflected
  // PDL du compte + PDL partagés (admin, MED-112) : en impersonation, les détails du PDL
  // partagé (offre, liaison conso/production) doivent être trouvés comme ceux d'un PDL propre
  const { allPdls: allPDLs } = useAllPdls()
  const selectedPDLForFetch = allPDLs.find(p => p.usage_point_id === selectedPDL)

  // States
  const [isChartSectionExpanded, setIsChartSectionExpanded] = useState(false)
  const [dateRange, setDateRange] = useState<{start: string, end: string} | null>(null)
  const [isPowerSectionExpanded, setIsPowerSectionExpanded] = useState(true)
  const [isStatsSectionExpanded, setIsStatsSectionExpanded] = useState(true)
  const [isDetailSectionExpanded, setIsDetailSectionExpanded] = useState(true)
  const [detailWeekOffset, setDetailWeekOffset] = useState<number>(0)
  const [loadingProgress, setLoadingProgress] = useState({ current: 0, total: 0, currentRange: '' })
  const [isLoadingDetailed, setIsLoadingDetailed] = useState(false)
  const [dailyLoadingComplete, setDailyLoadingComplete] = useState(false)
  const [powerLoadingComplete, setPowerLoadingComplete] = useState(false)
  const [allLoadingComplete, setAllLoadingComplete] = useState(false)
  const [hcHpCalculationTrigger, setHcHpCalculationTrigger] = useState(0)
  const [, setHcHpCalculationComplete] = useState(false)
  const [dataLimitWarning, setDataLimitWarning] = useState<string | null>(null)
  const [isDarkMode, setIsDarkMode] = useState(false)
  const [isInitialLoadingFromCache, setIsInitialLoadingFromCache] = useState(false)
  const [isLoadingExiting, setIsLoadingExiting] = useState(false)
  const [isInfoExpanded, setIsInfoExpanded] = useState(true)
  const [isInitializing, setIsInitializing] = useState(true)

  // Reset all display states when PDL changes
  useEffect(() => {
    logger.log('[Consumption] PDL changed, resetting display states')
    setIsChartSectionExpanded(false)
    setIsStatsSectionExpanded(false)
    setIsDetailSectionExpanded(false)
    setIsPowerSectionExpanded(false)
    setDailyLoadingComplete(false)
    setPowerLoadingComplete(false)
    setAllLoadingComplete(false)
    setDateRange(null)
    setDetailWeekOffset(0)
    setLoadingProgress({ current: 0, total: 0, currentRange: '' })
    setIsInitialLoadingFromCache(false)
    setIsLoadingExiting(false)
    setIsInfoExpanded(true)
    setIsInitializing(true)
  }, [selectedPDL])

  // Detect dark mode
  useEffect(() => {
    const checkDarkMode = () => {
      setIsDarkMode(document.documentElement.classList.contains('dark'))
    }
    checkDarkMode()
    const observer = new MutationObserver(checkDarkMode)
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class']
    })
    return () => observer.disconnect()
  }, [])

  // End initialization after cache has time to hydrate
  useEffect(() => {
    const timer = setTimeout(() => {
      setIsInitializing(false)
    }, 100) // Short delay for cache hydration
    return () => clearTimeout(timer)
  }, [selectedPDL])

  // Calculate detail date range
  // Use LOCAL time for user's perspective (France timezone)
  const detailDateRange = useMemo(() => {
    if (!dateRange) return null

    const now = new Date()
    const yesterday = new Date(
      now.getFullYear(),
      now.getMonth(),
      now.getDate() - 1,
      12, 0, 0, 0  // Use noon to avoid DST edge cases
    )

    const offsetDays = detailWeekOffset * 7

    let endDate_obj = new Date(
      yesterday.getFullYear(),
      yesterday.getMonth(),
      yesterday.getDate() - offsetDays,
      12, 0, 0, 0
    )

    if (endDate_obj > yesterday) {
      endDate_obj = new Date(yesterday)
    }

    const startDate_obj = new Date(
      endDate_obj.getFullYear(),
      endDate_obj.getMonth(),
      endDate_obj.getDate() - 6,
      12, 0, 0, 0
    )

    const startDate = startDate_obj.getFullYear() + '-' +
                      String(startDate_obj.getMonth() + 1).padStart(2, '0') + '-' +
                      String(startDate_obj.getDate()).padStart(2, '0')
    const endDate = endDate_obj.getFullYear() + '-' +
                    String(endDate_obj.getMonth() + 1).padStart(2, '0') + '-' +
                    String(endDate_obj.getDate()).padStart(2, '0')

    return { start: startDate, end: endDate }
  }, [dateRange, detailWeekOffset])

  // Use custom hooks
  const {
    activePdls: allActivePdls,
    selectedPDLDetails,
    consumptionData,
    maxPowerData,
    detailData,
    isLoadingConsumption,
    isLoadingPower,
    isLoadingDetail,
    queryClient
  } = useConsumptionData(selectedPDL, dateRange, detailDateRange)

  // Filter PDLs to only show those with consumption capability
  const activePdls = useMemo(() => {
    return allActivePdls.filter(pdl => pdl.has_consumption === true)
  }, [allActivePdls])

  // Heures creuses de la page : offre Zen Flex choisie (grille EDF, MED-237), règle de l'offre (MED-313),
  // repli Tempo, plages du PDL
  const { selectedOffer, offpeakHours, curveOffpeakHours, offerOffpeakRangesAt, ejpCalendar, ignoreSeasons } = useKwhOffpeak(selectedPDLDetails)

  const {
    chartData,
    powerByYearData,
    detailByDayData,
    hcHpByYear,
    monthlyHcHpByYear
  } = useConsumptionCalcs({
    consumptionData,
    maxPowerData,
    detailData,
    selectedPDL,
    selectedPDLDetails,
    selectedOffer,
    ejpCalendar,
    hcHpCalculationTrigger,
    detailDateRange
  })

  // Label descriptif pour les blocs basés sur les préférences utilisateur
  const presetLabel = useMemo(() => {
    const getRefDate = (): string => {
      switch (preset) {
        case 'calendar':
          return `1er ${MONTH_LABELS[0].toLowerCase()}`
        case 'tempo':
          return `1er ${MONTH_LABELS[8].toLowerCase()}`
        case 'custom':
          return `${customDate.day} ${MONTH_LABELS[customDate.month - 1].toLowerCase()}`
        default:
          return ''
      }
    }
    const refDate = getRefDate()
    if (!refDate) return ''
    return `Consommation à partir du ${refDate} (${DATE_PRESET_LABELS[preset]})`
  }, [preset, customDate])

  useConsumptionFetch({
    selectedPDL,
    selectedPDLDetails,
    setDateRange,
    setIsChartSectionExpanded,
    setIsDetailSectionExpanded,
    setIsStatsSectionExpanded,
    setIsPowerSectionExpanded,
    setHcHpCalculationComplete,
    setDailyLoadingComplete,
    setPowerLoadingComplete,
    setAllLoadingComplete,
    setIsLoadingDetailed,
    setLoadingProgress,
    setHcHpCalculationTrigger,
  })

  // Hook for demo auto-fetch - uses the same unified fetch as the header
  const { fetchAllData } = useUnifiedDataFetch({
    selectedPDL,
    selectedPDLDetails: selectedPDLForFetch,
    allPDLs,
    pageContext: 'consumption',
  })

  // NOTE: Fetch function registration is now handled by the unified hook in PageHeader
  // We don't register fetchConsumptionData here to avoid conflicts and infinite loops
  // The PageHeader component uses useUnifiedDataFetch which fetches all data types

  // Check if ANY consumption data is in cache (to determine if we should auto-load)
  // Use state to track cache instead of useMemo for better reactivity
  const [cacheCheckTrigger, setCacheCheckTrigger] = useState(0)

  const hasDataInCache = useMemo(() => {
    // Force recalculation by depending on cacheCheckTrigger
    void cacheCheckTrigger

    if (!selectedPDL) return false

    // Check for consumptionDetail data (unified cache key)
    const detailQuery = queryClient.getQueryCache().find({
      queryKey: ['consumptionDetail', selectedPDL],
    })

    if (detailQuery?.state.data) {
      const data = detailQuery.state.data as any
      const readings = getReadings(data?.data)
      if (readings.length > 0) {
        logger.log('[Cache] ✓ Found consumptionDetail:', readings.length, 'points')
        return true
      }
    }

    // Also check daily consumption data (unified cache key)
    const dailyQuery = queryClient.getQueryCache().find({
      queryKey: ['consumptionDaily', selectedPDL],
    })

    if (dailyQuery?.state.data) {
      const data = dailyQuery.state.data as any
      const readings = getReadings(data?.data)
      if (readings.length > 0) {
        logger.log('[Cache] ✓ Found consumptionDaily:', readings.length, 'days')
        return true
      }
    }

    return false
  }, [selectedPDL, queryClient, cacheCheckTrigger])

  // Poll for cache updates every 500ms for 5 seconds after component mount
  // This catches data fetched by the header button
  useEffect(() => {
    let pollCount = 0
    const maxPolls = 10 // 5 seconds total

    const interval = setInterval(() => {
      pollCount++
      setCacheCheckTrigger(prev => prev + 1)

      if (pollCount >= maxPolls || hasDataInCache) {
        clearInterval(interval)
      }
    }, 500)

    return () => clearInterval(interval)
  }, [selectedPDL]) // Re-run when PDL changes

  // Auto-fetch data for demo account
  useEffect(() => {
    // Reset demoAutoFetchDone when PDL changes
    if (selectedPDL && selectedPDL !== lastAutoFetchPDL.current) {
      demoAutoFetchDone.current = false
    }

    if (isDemo && selectedPDL && selectedPDLForFetch && !demoAutoFetchDone.current && !hasDataInCache && !isInitializing) {
      logger.log('[DEMO] Auto-fetching consumption data for demo account')
      demoAutoFetchDone.current = true
      lastAutoFetchPDL.current = selectedPDL
      // Small delay to ensure everything is mounted
      setTimeout(async () => {
        setIsLoading(true)
        try {
          await fetchAllData()
        } finally {
          setIsLoading(false)
        }
      }, 300)
    }
  }, [isDemo, selectedPDL, selectedPDLForFetch, hasDataInCache, isInitializing, setIsLoading, fetchAllData])

  // Auto-set selectedPDL when there's only one active PDL
  useEffect(() => {
    if (activePdls.length > 0 && !selectedPDL) {
      setSelectedPDL(activePdls[0].usage_point_id)
    }
  }, [activePdls, selectedPDL])

  // Check data limits
  useEffect(() => {
    if (selectedPDLDetails) {
      if (!selectedPDLDetails.has_consumption) {
        setDataLimitWarning("Ce point de livraison n'a pas l'option consommation activée. Vous pouvez l'activer depuis le tableau de bord.")
      } else {
        setDataLimitWarning(null)
      }
    }
  }, [selectedPDLDetails])

  // Track loading completion
  useEffect(() => {
    if (consumptionData && !isLoadingConsumption) {
      setDailyLoadingComplete(true)
    }
  }, [consumptionData, isLoadingConsumption])

  useEffect(() => {
    if (maxPowerData && !isLoadingPower) {
      setPowerLoadingComplete(true)
    }
  }, [maxPowerData, isLoadingPower])

  useEffect(() => {
    if (dailyLoadingComplete && powerLoadingComplete && !isLoadingDetailed) {
      setAllLoadingComplete(true)
      setIsChartSectionExpanded(true)
      setIsStatsSectionExpanded(true)
      setIsDetailSectionExpanded(true)
      setIsPowerSectionExpanded(true)
    }
  }, [dailyLoadingComplete, powerLoadingComplete, isLoadingDetailed])

  // Trigger HC/HP calculation
  useEffect(() => {
    // offpeakHours en dépendance : le catalogue des offres (Zen Flex) peut arriver après les relevés
    if (hcHpCalculationTrigger > 0 && (offpeakHours || ejpCalendar)) {
      setTimeout(() => {
        setHcHpCalculationComplete(true)
      }, 500)
    }
  }, [hcHpCalculationTrigger, offpeakHours, ejpCalendar])

  // Auto-load dateRange from cache when page loads (ALWAYS if cache exists)
  // This runs when cache is detected OR when new data arrives
  useEffect(() => {
    // Only set dateRange if it's null and we have cache
    if (!dateRange && selectedPDL && hasDataInCache) {
      logger.log('[Auto-load] No dateRange set but cache detected - setting dateRange from cache')

      // Show loading overlay while hydrating cache data
      setIsInitialLoadingFromCache(true)

      // Calculate date range (same as in fetchConsumptionData)
      // Use LOCAL time for user's perspective
      const now = new Date()
      const yesterday = new Date(
        now.getFullYear(),
        now.getMonth(),
        now.getDate() - 1,
        12, 0, 0, 0  // Use noon to avoid DST edge cases
      )
      const startDate_obj = new Date(
        yesterday.getFullYear(),
        yesterday.getMonth(),
        yesterday.getDate() - 1094,
        12, 0, 0, 0
      )
      const startDate = startDate_obj.getFullYear() + '-' +
                        String(startDate_obj.getMonth() + 1).padStart(2, '0') + '-' +
                        String(startDate_obj.getDate()).padStart(2, '0')
      const endDate = yesterday.getFullYear() + '-' +
                      String(yesterday.getMonth() + 1).padStart(2, '0') + '-' +
                      String(yesterday.getDate()).padStart(2, '0')

      logger.log('[Auto-load] Setting date range:', startDate, 'to', endDate)

      setDateRange({ start: startDate, end: endDate })

      // Set loading states to complete so sections expand
      setTimeout(() => {
        setDailyLoadingComplete(true)
        setPowerLoadingComplete(true)
        setAllLoadingComplete(true)
        setIsChartSectionExpanded(true)
        setIsStatsSectionExpanded(true)
        setIsDetailSectionExpanded(true)
        setIsPowerSectionExpanded(true)
        // Trigger HC/HP calculation for cached data
        setHcHpCalculationTrigger(prev => prev + 1)
        // Trigger exit animation
        setIsLoadingExiting(true)
        // Hide loading overlay after exit animation completes (300ms)
        setTimeout(() => {
          setIsInitialLoadingFromCache(false)
          setIsLoadingExiting(false)
        }, 300)

        logger.log('[Auto-load] All states set - graphs should be visible')
      }, 500) // Small delay to let React Query hydrate and show loading state
    }
  }, [selectedPDL, hasDataInCache, dateRange, queryClient])

  // NOTE: Auto-fetch disabled - user must click "Récupérer" button manually
  // The effect above (Auto-load dateRange from cache) still works to display cached data
  // without making any API calls

  // Mark daily consumption loading as complete (whether success or error)
  useEffect(() => {
    logger.log('[Loading Check] Daily:', { dateRange: !!dateRange, isLoading: isLoadingConsumption, hasData: !!consumptionData })
    if (dateRange && !isLoadingConsumption && consumptionData) {
      logger.log('[Loading] ✓ Daily consumption complete')
      setDailyLoadingComplete(true)
    }
  }, [dateRange, isLoadingConsumption, consumptionData])

  // Mark power loading as complete
  useEffect(() => {
    logger.log('[Loading Check] Power:', { dateRange: !!dateRange, isLoading: isLoadingPower, hasData: !!maxPowerData })
    if (dateRange && !isLoadingPower && maxPowerData) {
      logger.log('[Loading] ✓ Power complete')
      setPowerLoadingComplete(true)
    }
  }, [dateRange, isLoadingPower, maxPowerData])

  // Check if data came from cache, mark as complete immediately
  useEffect(() => {
    if (dateRange && !isLoadingConsumption && !isLoadingPower && !isLoadingDetailed &&
        consumptionData && maxPowerData) {
      // Data came from cache, mark as complete immediately
      setDailyLoadingComplete(true)
      setPowerLoadingComplete(true)
      setAllLoadingComplete(true)
    }
  }, [dateRange, isLoadingConsumption, isLoadingPower, isLoadingDetailed, consumptionData, maxPowerData])

  // Check if all loading is complete (daily, power, and detailed if it was started)
  useEffect(() => {
    const dailyAndPowerDone = dailyLoadingComplete && powerLoadingComplete
    const detailedDone = !isLoadingDetailed || loadingProgress.total === 0

    if (dailyAndPowerDone && detailedDone) {
      // Wait a bit to show the completed status before hiding
      const timer = setTimeout(() => {
        setAllLoadingComplete(true)
      }, 1000) // 1 second delay
      return () => clearTimeout(timer)
    }
  }, [dailyLoadingComplete, powerLoadingComplete, isLoadingDetailed, loadingProgress.total])

  // Auto-expand all sections when loading is complete (and collapse info section)
  useEffect(() => {
    logger.log('[Loading] allLoadingComplete changed:', allLoadingComplete)
    if (allLoadingComplete) {
      logger.log('[Loading] ✓ All loading complete - expanding sections, collapsing info')
      setIsStatsSectionExpanded(true)
      setIsChartSectionExpanded(true)
      setIsDetailSectionExpanded(true)
      setIsPowerSectionExpanded(true)
      setIsInfoExpanded(false) // Collapse info section when data is loaded
    }
  }, [allLoadingComplete])

  // Mark HC/HP calculation as complete when data is ready
  useEffect(() => {
    if (!isLoadingDetailed && hcHpByYear.length > 0) {
      // Give a small delay to ensure the calculation is fully rendered
      const timer = setTimeout(() => {
        setHcHpCalculationComplete(true)
      }, 500)
      return () => clearTimeout(timer)
    } else {
      setHcHpCalculationComplete(false)
    }
  }, [isLoadingDetailed, hcHpByYear.length])

  // Block rendering during initialization to prevent flash of content
  if (isInitializing) {
    return <div className="w-full" />
  }

  // Show loading overlay when loading cached data
  // Display blurred placeholder content behind the loading spinner
  if (isInitialLoadingFromCache) {
    return (
      <div className="w-full">
        <LoadingOverlay dataType="consumption" isExiting={isLoadingExiting}>
          <LoadingPlaceholder type="consumption" />
        </LoadingOverlay>
      </div>
    )
  }

  return (
    <div className="w-full">
      {/* Warning if PDL has limited data */}
      {dataLimitWarning && (
        <div className="mb-6 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg flex items-center gap-2">
          <span className="text-blue-600 dark:text-blue-400 text-lg flex-shrink-0">ℹ️</span>
          <p className="text-sm text-blue-800 dark:text-blue-200">
            {dataLimitWarning}
          </p>
        </div>
      )}

      {/* Empty State - No data loaded */}
      {!hasDataInCache && !allLoadingComplete && (
        <div className="rounded-xl shadow-md border bg-white dark:bg-gray-800 border-gray-300 dark:border-gray-700 transition-colors duration-200">
          <div className="flex flex-col items-center justify-center py-16 px-6 text-center">
            <div className="w-20 h-20 rounded-full bg-primary-100 dark:bg-primary-900/30 flex items-center justify-center mb-6">
              <Database className="w-10 h-10 text-primary-600 dark:text-primary-400" />
            </div>
            <h3 className="text-xl font-semibold text-gray-900 dark:text-white mb-2">
              Aucune donnée de consommation
            </h3>
            <p className="text-gray-600 dark:text-gray-400 max-w-md mb-6">
              Pour afficher vos statistiques et graphiques de consommation,
              lancez la récupération des données en cliquant sur le bouton
              <span className="font-semibold text-primary-600 dark:text-primary-400"> Récupérer </span>
              en haut à droite de la page.
            </p>
            <div className="flex items-center gap-2 text-sm text-gray-500 dark:text-gray-400">
              <span>Sélectionnez un point de livraison</span>
              <ArrowRight className="w-4 h-4" />
              <span>Cliquez sur "Récupérer"</span>
              <ArrowRight className="w-4 h-4" />
              <span>Visualisez vos données</span>
            </div>
          </div>
        </div>
      )}

      {/* Statistics Section - Collapsible (only show if data is available) */}
      <AnimatedSection isVisible={hasDataInCache || allLoadingComplete} delay={0}>
        <div className="rounded-xl shadow-md border bg-white dark:bg-gray-800 border-gray-300 dark:border-gray-700 transition-colors duration-200">
          <div
            className={`flex items-center justify-between p-6 ${
              allLoadingComplete ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
            }`}
            onClick={() => {
              if (allLoadingComplete) {
                setIsStatsSectionExpanded(!isStatsSectionExpanded)
              }
            }}
          >
            <div className="flex items-center gap-2">
              <Zap className="text-amber-500 dark:text-amber-400" size={20} />
              <h2 className="text-lg font-semibold text-gray-900 dark:text-white">
                Statistiques de consommation
              </h2>
            </div>
            <div className="flex items-center gap-2 text-gray-600 dark:text-gray-400">
              {isStatsSectionExpanded ? (
                <span className="text-sm">Réduire</span>
              ) : (
                <span className="text-sm">Développer</span>
              )}
              <svg
                className={`w-5 h-5 transition-transform duration-200 ${
                  isStatsSectionExpanded ? 'rotate-180' : ''
                }`}
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </div>
          </div>

          {isStatsSectionExpanded && allLoadingComplete && (
            <div className="px-6 pb-6">
              {/* Yearly Statistics Cards - preset ou rolling */}
              {preset !== 'rolling' && chartData.byYearPreset && chartData.byYearPreset.length > 0 ? (
                <YearlyStatCards
                  chartData={{ ...chartData, byYear: chartData.byYearPreset }}
                  consumptionData={consumptionData}
                  title={presetLabel}
                />
              ) : (
                <YearlyStatCards
                  chartData={chartData}
                  consumptionData={consumptionData}
                />
              )}

              {/* HC/HP Distribution */}
              <HcHpDistribution
                hcHpByYear={hcHpByYear}
                selectedPDLDetails={selectedPDLDetails}
                selectedOffer={selectedOffer}
              />
            </div>
          )}
        </div>
      </AnimatedSection>

      {/* Charts Section - Annual Curve */}
      <AnimatedSection isVisible={hasDataInCache || allLoadingComplete} delay={100}>
        <div className="mt-6 rounded-xl shadow-md border bg-white dark:bg-gray-800 border-gray-300 dark:border-gray-700 transition-colors duration-200">
          <div
            className={`flex items-center justify-between p-6 ${
              allLoadingComplete ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
            }`}
            onClick={() => {
              if (allLoadingComplete) {
                setIsChartSectionExpanded(!isChartSectionExpanded)
              }
            }}
          >
            <div className="flex items-center gap-2">
              <BarChart3 className="text-emerald-500 dark:text-emerald-400" size={20} />
              <h2 className="text-lg font-semibold text-gray-900 dark:text-white">
                Graphiques de consommation
              </h2>
            </div>
            <div className="flex items-center gap-2 text-gray-600 dark:text-gray-400">
              {isChartSectionExpanded ? (
                <span className="text-sm">Réduire</span>
              ) : (
                <span className="text-sm">Développer</span>
              )}
              <svg
                className={`w-5 h-5 transition-transform duration-200 ${
                  isChartSectionExpanded ? 'rotate-180' : ''
                }`}
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </div>
          </div>

          {isChartSectionExpanded && allLoadingComplete && (
            <div className="px-6 pb-6 space-y-8">
              {/* Yearly Consumption by Month */}
              <YearlyConsumption
                chartData={chartData}
                consumptionData={consumptionData}
                isDarkMode={isDarkMode}
              />

              {/* Annual Curve - preset ou rolling */}
              {preset !== 'rolling' && chartData.yearsByPreset && chartData.yearsByPreset.length > 0 ? (
                <AnnualCurve
                  chartData={{ ...chartData, yearsByPeriod: chartData.yearsByPreset }}
                  isDarkMode={isDarkMode}
                  title={presetLabel}
                />
              ) : (
                <AnnualCurve
                  chartData={chartData}
                  isDarkMode={isDarkMode}
                />
              )}
            </div>
          )}
        </div>
      </AnimatedSection>

      {/* Detailed Consumption Section */}
      <AnimatedSection isVisible={hasDataInCache || allLoadingComplete} delay={200}>
        <div className="mt-6 rounded-xl shadow-md border bg-white dark:bg-gray-800 border-gray-300 dark:border-gray-700 transition-colors duration-200">
          <div
            className={`flex items-center justify-between p-6 ${
              allLoadingComplete && detailByDayData.length > 0 ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
            }`}
            onClick={() => {
              if (allLoadingComplete && detailByDayData.length > 0) {
                setIsDetailSectionExpanded(!isDetailSectionExpanded)
              }
            }}
          >
            <div className="flex items-center gap-2">
              <LineChart className="text-indigo-500 dark:text-indigo-400" size={20} />
              <h2 className="text-lg font-semibold text-gray-900 dark:text-white">
                Courbe de charge détaillée
              </h2>
            </div>
            <div className="flex items-center gap-2 text-gray-600 dark:text-gray-400">
              {isDetailSectionExpanded ? (
                <span className="text-sm">Réduire</span>
              ) : (
                <span className="text-sm">Développer</span>
              )}
              <svg
                className={`w-5 h-5 transition-transform duration-200 ${
                  isDetailSectionExpanded ? 'rotate-180' : ''
                }`}
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </div>
          </div>

          {isDetailSectionExpanded && allLoadingComplete && detailByDayData.length > 0 && (
            <div className="px-6 pb-6 space-y-8">
              {/* Detailed Load Curve */}
              <DetailedCurve
                cacheKeyPrefix="consumptionDetail"
                curveName="Consommation"
                detailByDayData={detailByDayData}
                selectedPDL={selectedPDL}
                isDarkMode={isDarkMode}
                isLoadingDetail={isLoadingDetail}
                detailDateRange={detailDateRange}
                onWeekOffsetChange={setDetailWeekOffset}
                detailWeekOffset={detailWeekOffset}
                offpeakHours={curveOffpeakHours}
                offerOffpeakRangesAt={offerOffpeakRangesAt}
                ejpCalendar={ejpCalendar}
                ignoreSeasons={ignoreSeasons}
              />

              {/* Monthly HC/HP : monté avec ses données (offre arrivée tard), l'année par défaut est choisie au montage */}
              {monthlyHcHpByYear.length > 0 && (
                <MonthlyHcHp
                  monthlyHcHpByYear={monthlyHcHpByYear}
                  selectedPDLDetails={selectedPDLDetails}
                  selectedOffer={selectedOffer}
                  isDarkMode={isDarkMode}
                />
              )}

              {/* Info note */}
              {detailByDayData.length > 0 && (
                <div className="mt-4 p-4 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
                  <p className="text-sm text-blue-800 dark:text-blue-200">
                    <strong>ℹ️ Note :</strong> Ces graphiques montrent votre consommation électrique détaillée avec des mesures à intervalles réguliers
                    ({(() => {
                      // Pas de toute la courbe, pas celui du premier point : il peut changer en cours de période (MED-24)
                      const intervals = getIntervalLengths(detailData)
                      if (intervals.length !== 1) return 'variables'
                      const minutes = intervals[0].match(/^PT(\d+)M$/)?.[1]
                      return minutes ? `${minutes} minutes` : intervals[0]
                    })()})
                    pour les 7 derniers jours.
                    Cela vous permet d'identifier précisément vos pics de consommation et d'optimiser votre utilisation.
                    <br/><br/>
                    <strong>💡 Calcul :</strong> Les valeurs sont en puissance moyenne (kW) pour chaque intervalle.
                    L'énergie consommée pendant l'intervalle est calculée en tenant compte de la durée
                    (Énergie = Puissance × Durée). Le total journalier affiché dans les onglets correspond à la somme
                    de tous les intervalles de la journée.
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      </AnimatedSection>

      {/* Max Power Section */}
      <AnimatedSection isVisible={hasDataInCache || allLoadingComplete} delay={300}>
        <div className="mt-6 rounded-xl shadow-md border bg-white dark:bg-gray-800 border-gray-300 dark:border-gray-700 transition-colors duration-200">
          <div
            className={`flex items-center justify-between p-6 ${
              allLoadingComplete ? 'cursor-pointer' : 'cursor-not-allowed opacity-60'
            }`}
            onClick={() => {
              if (allLoadingComplete) {
                setIsPowerSectionExpanded(!isPowerSectionExpanded)
              }
            }}
          >
            <div className="flex items-center gap-2">
              <TrendingUp className="text-red-500 dark:text-red-400" size={20} />
              <h2 className="text-lg font-semibold text-gray-900 dark:text-white">Pics de puissance maximale</h2>
            </div>
            <div className="flex items-center gap-2 text-gray-600 dark:text-gray-400">
              {isPowerSectionExpanded ? (
                <span className="text-sm">Réduire</span>
              ) : (
                <span className="text-sm">Développer</span>
              )}
              <svg
                className={`w-5 h-5 transition-transform duration-200 ${
                  isPowerSectionExpanded ? 'rotate-180' : ''
                }`}
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </div>
          </div>

          {isPowerSectionExpanded && allLoadingComplete && powerByYearData.length > 0 && (
            <div className="px-6 pb-6">
              <PowerPeaks
                powerByYearData={powerByYearData}
                selectedPDLDetails={selectedPDLDetails}
                isDarkMode={isDarkMode}
              />
            </div>
          )}
        </div>
      </AnimatedSection>


      {/* Info Block Component - Always visible, collapsible */}
      <InfoBlock
        isExpanded={isInfoExpanded}
        onToggle={() => setIsInfoExpanded(!isInfoExpanded)}
      />
    </div>
  )
}