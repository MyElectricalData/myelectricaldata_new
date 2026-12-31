import { useState, useEffect, useRef, useMemo } from 'react'
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer, ReferenceArea } from 'recharts'
import { Download, BarChart3, Loader2, CalendarDays, CalendarRange } from 'lucide-react'
import { toast } from '@/stores/notificationStore'
import { useQueryClient } from '@tanstack/react-query'
import { logger } from '@/utils/logger'
import { useResponsiveDayCount } from '@/hooks/useResponsiveDayCount'
import { getIntervalLength, getReadings, getUnit, resamplePowerKw } from '@/utils/enedisMeasure'
import { comparedDays, detailCalendarStart } from '@/utils/historyRange'
import { EJP_PEAK_HOURS, ejpOffpeakRanges, type EjpCalendar } from '@/utils/ejp'
import { offpeakFraction, offpeakRangesResolver, parseFullOffpeakDays, parseOffpeakHours, parseOffpeakSeasons, type OffpeakRange } from '@/utils/offpeakHours'
import { zenFlexDateKey } from '@/utils/zenFlex'
import type { MeasureReading } from '@/types/api'

/**
 * Composant de bouton moderne réutilisable
 */
interface ModernButtonProps {
  variant?: 'primary' | 'secondary' | 'gradient'
  size?: 'sm' | 'md' | 'lg'
  icon?: React.ComponentType<{ size?: string | number; className?: string }>
  iconPosition?: 'left' | 'right'
  onClick?: () => void
  disabled?: boolean
  className?: string
  children: React.ReactNode
}

function ModernButton({
  variant = 'primary',
  size = 'md',
  icon: Icon,
  iconPosition = 'left',
  onClick,
  disabled = false,
  className = '',
  children
}: ModernButtonProps) {
  const baseClasses = 'inline-flex items-center justify-center font-medium rounded-lg transition-colors'

  const variantClasses = {
    primary: 'bg-primary-600 hover:bg-primary-700 text-white',
    secondary: 'bg-white dark:bg-gray-800 hover:bg-gray-50 dark:hover:bg-gray-700 text-gray-700 dark:text-gray-300 border border-gray-300 dark:border-gray-600',
    gradient: 'bg-gradient-to-r from-blue-500 to-indigo-600 hover:from-blue-600 hover:to-indigo-700 text-white'
  }

  const sizeClasses = {
    sm: 'px-3 py-2 text-sm gap-1.5',
    md: 'px-4 py-2.5 text-sm gap-2',
    lg: 'px-5 py-3 text-base gap-2'
  }

  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`${baseClasses} ${variantClasses[variant]} ${sizeClasses[size]} ${disabled ? 'opacity-50 cursor-not-allowed' : ''} ${className}`}
    >
      {Icon && iconPosition === 'left' && <Icon size={size === 'sm' ? 16 : 18} />}
      {children}
      {Icon && iconPosition === 'right' && <Icon size={size === 'sm' ? 16 : 18} />}
    </button>
  )
}

/**
 * Props pour le composant DetailedCurve
 */
export interface DetailedCurveProps {
  /** Préfixe de la clé de cache React Query (ex: 'consumptionDetail' ou 'productionDetail') */
  cacheKeyPrefix: 'consumptionDetail' | 'productionDetail'
  /** Nom affiché dans la légende du graphique (ex: 'Consommation' ou 'Production') */
  curveName: string
  /** Données journalières à afficher */
  detailByDayData: Array<{
    date: string
    data: Array<{ time: string; power: number; energyKwh: number; durationMinutes?: number }>
    totalEnergyKwh: number
  }>
  /** PDL actuellement sélectionné */
  selectedPDL: string | null
  /** Mode sombre actif */
  isDarkMode: boolean
  /** Indicateur de chargement */
  isLoadingDetail: boolean
  /** Plage de dates pour les données détaillées */
  detailDateRange: { start: string; end: string } | null
  /** Callback pour changer l'offset de semaine */
  onWeekOffsetChange: (offset: number) => void
  /** Offset de semaine actuel (0 = semaine courante, 1 = semaine dernière, etc.) */
  detailWeekOffset: number
  /** Plages HC du contrat (ex. ['22:00-06:00']) : absentes (BASE, production) = ni zone ombrée ni répartition HC/HP */
  offpeakHours?: string[] | Record<string, string> | Record<string, any>
  /**
   * Plages imposées par l'offre selon le jour (MED-313), null les jours où celles du compteur (offpeakHours)
   * s'appliquent. Référence stable attendue. Absente : offpeakHours seul.
   */
  offerOffpeakRangesAt?: (day: string) => OffpeakRange[] | null
  /**
   * Calendrier d'un PDL en EJP (issue #299) : heures normales et de pointe au lieu des HC et HP, zone ombrée sur la
   * pointe. null : pas encore chargé, aucune répartition. Passer alors offpeakHours et offerOffpeakRangesAt à undefined.
   */
  ejpCalendar?: EjpCalendar | null
  /** Offre Tempo : heures creuses fixes, les plages saisonnières (clé « seasons ») ne s'appliquent pas */
  ignoreSeasons?: boolean
}

type CurvePoint = { time: string; energyKwh: number; durationMinutes?: number; apiDatetime?: string }

/** Durée d'un point en minutes : celle du relevé, sinon l'écart au point suivant (≤ 1 h), sinon 30 min */
function pointMinutes(points: CurvePoint[], index: number): number {
  const own = points[index].durationMinutes
  if (own && own > 0) return own
  const next = points[index + 1]
  if (next) {
    const toMinutes = (t: string) => { const [h, m] = t.split(':').map(Number); return h * 60 + m }
    const gap = toMinutes(next.time) - toMinutes(points[index].time)
    if (gap > 0 && gap <= 60) return gap
  }
  return 30
}

/** Lot du cache qui porte un jour, et ses relevés de ce jour (chaque lot a son unité et son pas) */
type CachedDay = { data: unknown; readings: MeasureReading[] }

const frenchDay = (day: string) => day.split('-').reverse().join('/')

/**
 * Composant partagé pour afficher une courbe de charge détaillée
 * Utilisé par les pages Consumption et Production
 */
export function DetailedCurve({
  cacheKeyPrefix,
  curveName,
  detailByDayData,
  selectedPDL,
  isDarkMode,
  isLoadingDetail,
  detailDateRange,
  onWeekOffsetChange,
  detailWeekOffset,
  offpeakHours,
  offerOffpeakRangesAt,
  ejpCalendar,
  ignoreSeasons = false
}: DetailedCurveProps) {
  const queryClient = useQueryClient()

  // Heures creuses du contrat. Liste vide = rien : isOffpeakTime retomberait sur un 22h-6h par défaut
  // Plages du jour : heures creuses saisonnières (clé « seasons ») à partir de leur date de début, hors Tempo
  const offpeakRangesAt = useMemo(
    () => offpeakRangesResolver(offpeakHours, { ignoreSeasons }),
    [offpeakHours, ignoreSeasons]
  )
  const hasOffpeak = useMemo(
    () =>
      !!ejpCalendar ||
      !!offerOffpeakRangesAt ||
      parseOffpeakHours(offpeakHours).length > 0 ||
      (!ignoreSeasons && (parseOffpeakSeasons(offpeakHours) !== null || parseFullOffpeakDays(offpeakHours).length > 0)),
    [offpeakHours, offerOffpeakRangesAt, ejpCalendar, ignoreSeasons]
  )

  /**
   * Part HC de chaque point (au prorata des minutes, comme le graphe mensuel et l'export HA), avec les
   * plages du jour du point : jour de Paris du relevé s'il est connu, sinon celui de la journée.
   * EJP : part en heures normales, null pour un jour absent du calendrier.
   */
  const hcShares = (points: CurvePoint[], day: string) => points.map((point, index) => {
    const parisDay = point.apiDatetime ? zenFlexDateKey(point.apiDatetime) : day
    const ranges = ejpCalendar
      ? ejpOffpeakRanges(parisDay, ejpCalendar)
      : offerOffpeakRangesAt?.(parisDay) ?? offpeakRangesAt(parisDay)
    if (ranges === null) return null
    // Offre à règle et compteur sans plage : liste vide laissée à offpeakFraction, soit 22h-6h comme dans les blocs HC/HP
    if (ranges.length === 0 && !offerOffpeakRangesAt) return 0
    const [hour, minute] = point.time.split(':').map(Number)
    return offpeakFraction(hour, minute, pointMinutes(points, index), ranges)
  })

  /** kWh HC et HP d'une journée, null si la répartition d'un point est inconnue */
  const splitHcHp = (points: CurvePoint[], day: string) => {
    const shares = hcShares(points, day)
    let hc = 0
    let hp = 0
    for (const [index, point] of points.entries()) {
      const share = shares[index]
      if (share === null) return null
      hc += point.energyKwh * share
      hp += point.energyKwh * (1 - share)
    }
    return { hc, hp }
  }

  /** Plages HC du jour (EJP : pointe) sur l'axe des temps : une zone par suite contiguë de créneaux qui y sont en majorité */
  const offpeakAreas = (points: CurvePoint[], day: string) => {
    const shares = hcShares(points, day)
    const areas: Array<{ x1: string; x2: string }> = []
    let runStart = -1
    points.forEach((_, index) => {
      const share = shares[index]
      const isHc = share !== null && (ejpCalendar ? share < 0.5 : share >= 0.5)
      if (isHc && runStart < 0) runStart = index
      if (runStart >= 0 && (!isHc || index === points.length - 1)) {
        const runEnd = isHc ? index : index - 1
        // Les points sont horodatés au DÉBUT de l'intervalle : la zone va jusqu'au point suivant (fin du
        // dernier créneau HC, 06:00 pour 00:00-06:00). Dernier point de la journée : pas de suivant, la zone
        // s'arrête sur lui.
        const endPoint = points[runEnd + 1] ?? points[runEnd]
        areas.push({ x1: points[runStart].time, x2: endPoint.time })
        runStart = -1
      }
    })
    return areas
  }
  const [selectedDetailDay, setSelectedDetailDay] = useState(0)
  const [showDetailWeekComparison, setShowDetailWeekComparison] = useState(false)
  const [showDetailYearComparison, setShowDetailYearComparison] = useState(false)
  const [showDatePicker, setShowDatePicker] = useState(false)
  const [viewMonth, setViewMonth] = useState(new Date())
  const [hasAutoSelected, setHasAutoSelected] = useState(false)
  const [carouselStartIndex, setCarouselStartIndex] = useState(0)
  const [pendingDateSelection, setPendingDateSelection] = useState<string | null>(null)

  // Ref for the carousel container to measure width
  const carouselContainerRef = useRef<HTMLDivElement>(null)

  // Calculate optimal number of visible days based on container width (max 7 days)
  const visibleDayCount = useResponsiveDayCount(carouselContainerRef, 120, 7)

  // Reset auto-selection flag when PDL changes
  useEffect(() => {
    setHasAutoSelected(false)
  }, [selectedPDL])

  // Auto-select most recent day with data ONLY on initial load
  // Note: detailDateRange can be null when data comes from cache - we only need detailByDayData
  useEffect(() => {
    const hasUserNavigated = detailWeekOffset !== 0 || selectedDetailDay !== 0
    if (!selectedPDL || hasAutoSelected || hasUserNavigated) return

    if (detailByDayData.length === 0) {
      // No data yet - wait for data to load
      return
    }

    // detailByDayData is sorted newest first, so index 0 = most recent day with data
    setSelectedDetailDay(0)
    setHasAutoSelected(true)

    logger.info(`Auto-selected most recent day with data for ${curveName}`, {
      date: detailByDayData[0].date,
      totalDays: detailByDayData.length,
      weekOffset: detailWeekOffset,
      dayIndex: 0
    })
  }, [selectedPDL, detailByDayData, hasAutoSelected, detailWeekOffset, selectedDetailDay, curveName])

  // Auto-adjust selected day when data changes
  useEffect(() => {
    if (detailByDayData.length > 0) {
      if (selectedDetailDay >= detailByDayData.length) {
        setSelectedDetailDay(detailByDayData.length - 1)
      }
    }
  }, [detailByDayData, selectedDetailDay])

  // Auto-scroll carousel when selected day changes
  useEffect(() => {
    if (detailByDayData.length === 0) return

    const carouselEndIndex = carouselStartIndex + visibleDayCount - 1

    if (selectedDetailDay < carouselStartIndex) {
      setCarouselStartIndex(selectedDetailDay)
    } else if (selectedDetailDay > carouselEndIndex) {
      const newStartIndex = Math.max(0, selectedDetailDay - visibleDayCount + 1)
      setCarouselStartIndex(Math.min(
        detailByDayData.length - visibleDayCount,
        newStartIndex
      ))
    }
  }, [selectedDetailDay, detailByDayData.length, carouselStartIndex, visibleDayCount])

  // Handle pending date selection after data loads
  useEffect(() => {
    if (pendingDateSelection && detailByDayData.length > 0) {
      const targetIndex = detailByDayData.findIndex(d => d.date === pendingDateSelection)
      if (targetIndex !== -1) {
        setSelectedDetailDay(targetIndex)
        setPendingDateSelection(null)
        logger.info('Selected pending date', { date: pendingDateSelection, index: targetIndex })
      }
    }
  }, [pendingDateSelection, detailByDayData])

  // Relevés du cache par jour de Paris, le premier lot qui porte un jour gagne. Une seule passe par changement de
  // données, pour le calendrier et les comparaisons
  const cachedDays = useMemo(() => {
    const days = new Map<string, CachedDay>()
    if (!selectedPDL) return days

    const allDetailQueries = queryClient.getQueryCache().findAll({
      queryKey: [cacheKeyPrefix, selectedPDL],
      exact: false,
    })
    for (const query of allDetailQueries) {
      const data = (query.state.data as any)?.data
      for (const reading of getReadings(data)) {
        if (!reading.date) continue
        const day = zenFlexDateKey(reading.date)
        const cached = days.get(day)
        if (!cached) days.set(day, { data, readings: [reading] })
        else if (cached.data === data) cached.readings.push(reading)
      }
    }
    return days
  // detailByDayData: recompute when the parent loads data (memoized on the query cache content)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedPDL, cacheKeyPrefix, queryClient, detailByDayData])

  // Jours comparés au jour affiché, et ce que le cache en a : la même source pour les boutons, la courbe et l'avis
  const displayedDay = detailByDayData[selectedDetailDay]?.date
  const compared = displayedDay ? comparedDays(displayedDay) : null
  const weekAgo = compared ? cachedDays.get(compared.week) : undefined
  const yearAgo = compared?.yearExists ? cachedDays.get(compared.year) : undefined
  const weekComparisonAvailable = weekAgo !== undefined
  const yearComparisonAvailable = yearAgo !== undefined
  const weekNotice = compared && !weekAgo ? `Semaine -1 : aucune courbe pour le ${frenchDay(compared.week)}` : ''
  const yearNotice = !compared || yearAgo
    ? ''
    : compared.yearExists
      ? `Année -1 : aucune courbe pour le ${frenchDay(compared.year)}`
      : `Année -1 : le ${frenchDay(compared.year)} n'existe pas`

  // Une comparaison impossible pour le jour affiché est coupée : elle ne revient pas seule sur un autre jour.
  // Sans jour affiché (données en cours de rechargement), le choix est gardé
  useEffect(() => {
    if (!displayedDay) return
    if (!weekComparisonAvailable) setShowDetailWeekComparison(false)
    if (!yearComparisonAvailable) setShowDetailYearComparison(false)
  }, [displayedDay, weekComparisonAvailable, yearComparisonAvailable])

  const handleExport = () => {
    if (!detailByDayData[selectedDetailDay]) return
    const { date, data, totalEnergyKwh } = detailByDayData[selectedDetailDay]
    const split = ejpCalendar ? splitHcHp(data, date) : null
    const jsonData = JSON.stringify({
      date,
      data,
      totalEnergyKwh,
      // EJP : null quand le jour est absent du calendrier
      ...(ejpCalendar ? { normalKwh: split?.hc ?? null, peakKwh: split?.hp ?? null } : {})
    }, null, 2)
    navigator.clipboard.writeText(jsonData)
    toast.success('Données copiées dans le presse-papier')
  }

  const getComparisonData = () => {
    const points = detailByDayData[selectedDetailDay]?.data ?? []
    const times = points.map((point) => point.time)
    // Puissance moyenne (kW) comme la courbe principale, ramenée sur les créneaux du jour affiché :
    // le pas peut différer d'un jour à l'autre (MED-24)
    const powerOf = (cached: CachedDay | undefined) => cached && resamplePowerKw(
      cached.readings,
      times,
      getUnit(cached.data) || 'W',
      getIntervalLength(cached.data) || 'PT30M',
    )
    const weekPower = showDetailWeekComparison ? powerOf(weekAgo) : undefined
    const yearPower = showDetailYearComparison ? powerOf(yearAgo) : undefined

    return points.map((point, index) => ({
      ...point,
      ...(weekPower ? { powerWeekAgo: weekPower[index] } : {}),
      ...(yearPower ? { powerYearAgo: yearPower[index] } : {}),
    }))
  }

  const renderCalendar = () => {
    const todayUTC = new Date()
    const yesterdayUTC = new Date(Date.UTC(
      todayUTC.getUTCFullYear(),
      todayUTC.getUTCMonth(),
      todayUTC.getUTCDate() - 1,
      0, 0, 0, 0
    ))

    const currentMonth = viewMonth.getMonth()
    const currentYear = viewMonth.getFullYear()

    const firstDayOfMonth = new Date(currentYear, currentMonth, 1)
    // Adjust for French calendar starting on Monday (L)
    const startingDayOfWeek = (firstDayOfMonth.getDay() + 6) % 7
    const daysInMonth = new Date(currentYear, currentMonth + 1, 0).getDate()

    // Fenêtre Enedis (2 ans), élargie jusqu'à la donnée locale la plus ancienne quand la courbe remonte plus loin (MED-64)
    const twoYearsAgoUTC = new Date(Date.UTC(
      yesterdayUTC.getUTCFullYear() - 2,
      yesterdayUTC.getUTCMonth(),
      yesterdayUTC.getUTCDate(),
      0, 0, 0, 0
    ))
    const calendarStartUTC = detailCalendarStart(twoYearsAgoUTC, cachedDays.keys())

    const calendarDays = []
    const totalCells = Math.ceil((startingDayOfWeek + daysInMonth) / 7) * 7

    for (let i = 0; i < totalCells; i++) {
      const dayNumber = i - startingDayOfWeek + 1
      const isValidDay = dayNumber > 0 && dayNumber <= daysInMonth
      const dayDate = isValidDay ? new Date(Date.UTC(currentYear, currentMonth, dayNumber, 0, 0, 0, 0)) : null

      const isInRange = dayDate && dayDate <= yesterdayUTC && dayDate >= calendarStartUTC

      // La case est construite à minuit UTC : relue dans le fuseau du navigateur, elle désignerait la veille
      // à l'ouest de Greenwich
      const day = dayDate?.toISOString().slice(0, 10) ?? ''
      const hasData = Boolean(isInRange) && cachedDays.has(day)
      const isSelected = day !== '' && day === displayedDay

      calendarDays.push({
        dayNumber,
        isValidDay,
        isInRange,
        day,
        hasData,
        isSelected,
        date: dayDate
      })
    }

    return (
      <>
        <button
          onClick={() => setShowDatePicker(false)}
          className="absolute -top-2 -right-2 p-1.5 rounded-full bg-gray-200 dark:bg-gray-700 hover:bg-gray-300 dark:hover:bg-gray-600 transition-colors shadow-md"
        >
          <svg className="w-4 h-4 text-gray-700 dark:text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>

        <div className="flex items-center justify-between mb-4">
          <button
            onClick={() => setViewMonth(new Date(currentYear, currentMonth - 1, 1))}
            className="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
            </svg>
          </button>
          <h3 className="text-lg font-bold text-gray-900 dark:text-white">
            {viewMonth.toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' })}
          </h3>
          <button
            onClick={() => setViewMonth(new Date(currentYear, currentMonth + 1, 1))}
            className="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
            </svg>
          </button>
        </div>

        <div className="grid grid-cols-7 gap-1 mb-2">
          {['L', 'M', 'M', 'J', 'V', 'S', 'D'].map((day, i) => (
            <div key={i} className="text-center text-xs font-bold uppercase text-gray-600 dark:text-gray-400 py-2">
              {day}
            </div>
          ))}
        </div>

        <div className="grid grid-cols-7 gap-1">
          {calendarDays.map((day, i) => (
            <button
              key={i}
              disabled={!day.isValidDay || !day.hasData}
              onClick={() => {
                if (day.date && day.hasData) {
                  const daysDiff = Math.floor((yesterdayUTC.getTime() - day.date.getTime()) / (1000 * 60 * 60 * 24))
                  const newWeekOffset = Math.floor(daysDiff / 7)

                  const currentDataIndex = detailByDayData.findIndex(d => d.date === day.day)

                  if (currentDataIndex !== -1) {
                    setSelectedDetailDay(currentDataIndex)
                    setShowDatePicker(false)
                    toast.success(`Date sélectionnée : ${frenchDay(day.day)}`)
                  } else {
                    setPendingDateSelection(day.day)
                    onWeekOffsetChange(newWeekOffset)
                    setShowDatePicker(false)
                    toast.success(`Chargement de ${frenchDay(day.day)}...`)
                  }
                }
              }}
              title={day.isValidDay && day.isInRange && !day.hasData ? 'Aucune donnée disponible pour ce jour' : ''}
              className={`
                aspect-square p-2 rounded-lg text-sm font-medium transition-all duration-200
                ${!day.isValidDay ? 'invisible' : ''}
                ${day.isValidDay && !day.hasData ? 'text-gray-300 dark:text-gray-600 cursor-not-allowed opacity-40' : ''}
                ${day.isValidDay && day.hasData && !day.isSelected ? 'text-gray-700 dark:text-gray-300 hover:bg-primary-100 dark:hover:bg-primary-900/30 cursor-pointer' : ''}
                ${day.isSelected ? 'bg-primary-600 text-white font-bold shadow-lg scale-105' : ''}
              `}
            >
              {day.isValidDay ? day.dayNumber : ''}
            </button>
          ))}
        </div>
      </>
    )
  }

  return (
    <div>
      {/* Date selector + buttons - hidden on small screens (mobile), visible on sm and up */}
      <div className="hidden sm:flex sm:items-center sm:gap-3 mb-4">
        {/* Date display button */}
        <div className="relative flex-1">
          <button
            onClick={() => setShowDatePicker(!showDatePicker)}
            className="w-full px-4 py-3 rounded-xl border-2 border-primary-300 dark:border-primary-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-white font-medium focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent transition-all duration-200 cursor-pointer hover:border-primary-400 dark:hover:border-primary-600 text-center"
          >
            {(() => {
              if (!detailByDayData[selectedDetailDay]) return 'Sélectionner...'
              const selectedDate = new Date(detailByDayData[selectedDetailDay].date + 'T00:00:00')
              return selectedDate.toLocaleDateString('fr-FR', {
                weekday: 'long',
                day: 'numeric',
                month: 'long',
                year: 'numeric'
              })
            })()}
          </button>

          {/* Custom date picker dropdown */}
          {showDatePicker && (
            <>
              <div
                className="fixed inset-0 z-40"
                onClick={() => setShowDatePicker(false)}
              />
              <div className="absolute left-0 z-50 mt-2 w-full max-w-md bg-white dark:bg-gray-800 rounded-xl shadow-2xl border-2 border-primary-300 dark:border-primary-700 p-6">
                {renderCalendar()}
              </div>
            </>
          )}
        </div>

        {/* Quick access buttons */}
        <ModernButton
          variant="secondary"
          size="md"
          onClick={() => {
            setSelectedDetailDay(0)
            toast.success("Retour à la veille")
          }}
        >
          Hier
        </ModernButton>
        <ModernButton
          variant="secondary"
          size="md"
          onClick={() => {
            const now = new Date()
            const targetDate = new Date(
              now.getFullYear(),
              now.getMonth(),
              now.getDate() - 8,
              12, 0, 0, 0
            )
            const targetDateStr = targetDate.getFullYear() + '-' +
              String(targetDate.getMonth() + 1).padStart(2, '0') + '-' +
              String(targetDate.getDate()).padStart(2, '0')

            const targetIndex = detailByDayData.findIndex(d => d.date === targetDateStr)
            if (targetIndex !== -1) {
              setSelectedDetailDay(targetIndex)
              toast.success("Semaine dernière sélectionnée")
            } else {
              toast.error("Données non disponibles pour cette date")
            }
          }}
        >
          Semaine dernière
        </ModernButton>
        <ModernButton
          variant="secondary"
          size="md"
          onClick={() => {
            const now = new Date()
            const targetDate = new Date(
              now.getFullYear() - 1,
              now.getMonth(),
              now.getDate() - 1,
              12, 0, 0, 0
            )
            const targetDateStr = targetDate.getFullYear() + '-' +
              String(targetDate.getMonth() + 1).padStart(2, '0') + '-' +
              String(targetDate.getDate()).padStart(2, '0')

            const targetIndex = detailByDayData.findIndex(d => d.date === targetDateStr)
            if (targetIndex !== -1) {
              setSelectedDetailDay(targetIndex)
              toast.success("Il y a un an sélectionné")
            } else {
              toast.error("Données non disponibles pour cette date")
            }
          }}
        >
          Il y a un an
        </ModernButton>
        <ModernButton
          variant="primary"
          size="md"
          icon={Download}
          iconPosition="left"
          onClick={handleExport}
        >
          Export JSON
        </ModernButton>
      </div>

      {/* Day selector tabs with carousel navigation */}
      <div ref={carouselContainerRef} className="hidden lg:flex lg:items-center gap-2 mb-4">
        {/* Navigation and day tabs - full width */}
        <div className="flex items-center gap-2 flex-1 overflow-hidden py-3 px-2">
          {/* Left button */}
          <button
            onClick={() => {
              if (selectedDetailDay === 0 && detailWeekOffset > 0) {
                onWeekOffsetChange(Math.max(0, detailWeekOffset - 1))
                setSelectedDetailDay(999)
                toast.success('Chargement de la semaine suivante...')
              } else if (selectedDetailDay > 0) {
                setSelectedDetailDay(prev => prev - 1)
                if (selectedDetailDay === carouselStartIndex) {
                  setCarouselStartIndex(Math.max(0, carouselStartIndex - 1))
                }
              }
            }}
            disabled={(selectedDetailDay === 0 && detailWeekOffset === 0) || isLoadingDetail}
            className="flex-shrink-0 p-2 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
            title={selectedDetailDay === 0 && detailWeekOffset > 0 ? "Semaine suivante (plus récente)" : "Jour suivant (plus récent)"}
          >
            {isLoadingDetail && selectedDetailDay === 0 ? (
              <Loader2 className="w-5 h-5 animate-spin" />
            ) : (
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
              </svg>
            )}
          </button>

          {/* Tabs container - carousel with visible days */}
          <div className="flex-1 flex gap-2 overflow-hidden">
            {detailByDayData
              .slice(carouselStartIndex, carouselStartIndex + visibleDayCount)
              .map((dayData, displayIdx) => {
                const idx = carouselStartIndex + displayIdx
                const date = new Date(dayData.date)
                const dayLabel = date.toLocaleDateString('fr-FR', {
                  weekday: 'short',
                  day: '2-digit',
                  month: 'short',
                  // AAAA-MM-JJ = minuit UTC : à l'ouest de Greenwich, l'onglet afficherait la veille
                  timeZone: 'UTC'
                })

                return (
                  <button
                    key={dayData.date}
                    onClick={() => setSelectedDetailDay(idx)}
                    className={`flex-1 min-w-0 px-3 py-2 font-medium transition-colors rounded-lg ${
                      selectedDetailDay === idx
                        ? 'text-primary-600 dark:text-primary-400 bg-primary-50 dark:bg-primary-900/20'
                        : 'text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-700/30'
                    }`}
                  >
                    <div className="flex flex-col items-center gap-0.5">
                      <span className="text-sm whitespace-nowrap">{dayLabel}</span>
                      <span className="text-xs font-semibold text-blue-600 dark:text-blue-400 whitespace-nowrap">
                        {dayData.totalEnergyKwh.toFixed(2)} kWh
                      </span>
                      {hasOffpeak && (() => {
                        const split = splitHcHp(dayData.data, dayData.date)
                        if (!split) {
                          return (
                            <span className="text-[10px] leading-tight text-amber-600 dark:text-amber-300" title="Jour ou veille absent du calendrier EJP">
                              EJP inconnu
                            </span>
                          )
                        }
                        const { hc, hp } = split
                        return (
                          <span className="flex flex-wrap justify-center gap-x-1.5 text-[10px] leading-tight whitespace-nowrap">
                            <span className="text-indigo-600 dark:text-indigo-300">{ejpCalendar ? 'Normales' : 'HC'} {hc.toFixed(2)} kWh</span>
                            <span className="text-orange-600 dark:text-orange-300">{ejpCalendar ? 'Pointe' : 'HP'} {hp.toFixed(2)} kWh</span>
                          </span>
                        )
                      })()}
                    </div>
                  </button>
                )
              })}
          </div>

          {/* Right button */}
          <button
            onClick={() => {
              if (selectedDetailDay === detailByDayData.length - 1) {
                onWeekOffsetChange(detailWeekOffset + 1)
                setSelectedDetailDay(0)
                setCarouselStartIndex(0)
                toast.success('Chargement de la semaine précédente...')
              } else {
                setSelectedDetailDay(prev => prev + 1)
                const nextDayIndex = selectedDetailDay + 1
                const carouselEndIndex = carouselStartIndex + visibleDayCount - 1
                if (nextDayIndex > carouselEndIndex) {
                  setCarouselStartIndex(Math.min(
                    detailByDayData.length - visibleDayCount,
                    carouselStartIndex + 1
                  ))
                }
              }
            }}
            disabled={isLoadingDetail}
            className="flex-shrink-0 p-2 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
            title={selectedDetailDay === detailByDayData.length - 1 ? "Semaine précédente (plus ancienne)" : "Jour précédent (plus ancien)"}
          >
            {isLoadingDetail && selectedDetailDay === detailByDayData.length - 1 ? (
              <Loader2 className="w-5 h-5 animate-spin" />
            ) : (
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
              </svg>
            )}
          </button>
        </div>
      </div>

      {/* Graph */}
      <div className="relative">
        <div className="bg-gray-50 dark:bg-gray-700/50 rounded-lg p-4 border border-gray-200 dark:border-gray-600 min-h-[500px]">
          {detailByDayData.length > 0 && detailByDayData[selectedDetailDay] ? (
            <>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm text-gray-600 dark:text-gray-400">
                  {detailByDayData[selectedDetailDay].data.length} points de mesure pour cette journée
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="w-full sm:w-auto text-xs text-gray-500 dark:text-gray-400">Comparer :</span>
                  <button
                    onClick={() => yearComparisonAvailable && setShowDetailYearComparison(!showDetailYearComparison)}
                    disabled={!yearComparisonAvailable}
                    title={yearNotice}
                    className={`flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-md transition-all duration-200 border-2 ${
                      !yearComparisonAvailable
                        ? 'text-gray-400 dark:text-gray-600 border-gray-200 dark:border-gray-700 cursor-not-allowed opacity-50'
                        : showDetailYearComparison
                        ? 'bg-amber-500/15 border-amber-500 text-amber-600 dark:text-amber-400'
                        : 'text-gray-600 dark:text-gray-400 border-gray-300 dark:border-gray-600 hover:border-amber-400 hover:text-amber-600 dark:hover:text-amber-400'
                    }`}
                  >
                    <CalendarRange size={12} className="flex-shrink-0" />
                    <span className="whitespace-nowrap">Année -1</span>
                  </button>
                  <button
                    onClick={() => weekComparisonAvailable && setShowDetailWeekComparison(!showDetailWeekComparison)}
                    disabled={!weekComparisonAvailable}
                    title={weekNotice}
                    className={`flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium rounded-md transition-all duration-200 border-2 ${
                      !weekComparisonAvailable
                        ? 'text-gray-400 dark:text-gray-600 border-gray-200 dark:border-gray-700 cursor-not-allowed opacity-50'
                        : showDetailWeekComparison
                        ? 'bg-emerald-500/15 border-emerald-500 text-emerald-600 dark:text-emerald-400'
                        : 'text-gray-600 dark:text-gray-400 border-gray-300 dark:border-gray-600 hover:border-emerald-400 hover:text-emerald-600 dark:hover:text-emerald-400'
                    }`}
                  >
                    <CalendarDays size={12} className="flex-shrink-0" />
                    <span className="whitespace-nowrap">Semaine -1</span>
                  </button>
                </div>
              </div>
              {/* Jour comparé absent : le dire, un bouton grisé ne dit pas pourquoi (invisible au toucher) */}
              {(weekNotice || yearNotice) && (
                <div className="mb-2 text-xs text-gray-500 dark:text-gray-400 sm:text-right">
                  {yearNotice && <p>{yearNotice}</p>}
                  {weekNotice && <p>{weekNotice}</p>}
                </div>
              )}
              {/* Warning message if viewing yesterday (J-1) and incomplete data */}
              {(() => {
                const todayUTC = new Date()
                const yesterdayUTC = new Date(Date.UTC(
                  todayUTC.getUTCFullYear(),
                  todayUTC.getUTCMonth(),
                  todayUTC.getUTCDate() - 1,
                  0, 0, 0, 0
                ))

                const dateStr = detailByDayData[selectedDetailDay].date
                const [year, month, day] = dateStr.split('-').map(Number)
                const selectedDataDateUTC = new Date(Date.UTC(year, month - 1, day, 0, 0, 0, 0))

                const isYesterday = selectedDataDateUTC.getTime() === yesterdayUTC.getTime()
                const hasIncompleteData = detailByDayData[selectedDetailDay].data.length < 40

                if (isYesterday && hasIncompleteData) {
                  return (
                    <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg">
                      <p className="text-sm text-blue-800 dark:text-blue-200">
                        <strong>Information :</strong> Les données de la veille (J-1) sont disponibles au plus tard à 11h le lendemain. Si vous ne voyez pas encore les données complètes, elles seront mises à jour automatiquement dans les prochaines heures.
                      </p>
                    </div>
                  )
                }
                return null
              })()}
              <ResponsiveContainer width="100%" height={400}>
                <LineChart data={getComparisonData()}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#9CA3AF" opacity={0.3} />
                  <XAxis
                    dataKey="time"
                    stroke={isDarkMode ? "#FFFFFF" : "#6B7280"}
                    style={{ fontSize: '11px', fill: isDarkMode ? '#FFFFFF' : '#6B7280' }}
                    interval="preserveStartEnd"
                  />
                  <YAxis
                    stroke={isDarkMode ? "#FFFFFF" : "#6B7280"}
                    style={{ fontSize: '14px', fill: isDarkMode ? '#FFFFFF' : '#6B7280' }}
                    label={{ value: 'Puissance (kW)', angle: -90, position: 'insideLeft', fill: isDarkMode ? '#FFFFFF' : '#6B7280' }}
                    domain={[0, 'auto']}
                  />
                  <Tooltip
                    cursor={{ stroke: '#3B82F6', strokeWidth: 2 }}
                    contentStyle={{
                      backgroundColor: '#1F2937',
                      border: '1px solid #374151',
                      borderRadius: '8px',
                      color: '#F9FAFB'
                    }}
                    formatter={(value: number, _name: string, props: any) => {
                      const dataPoint = props.payload
                      if (!dataPoint) return [`${value.toFixed(3)} kW`, 'Puissance moyenne']

                      return [
                        <div key="tooltip-content" className="flex flex-col gap-1">
                          <div className="font-semibold">{dataPoint.power.toFixed(3)} kW</div>
                          <div className="text-xs text-gray-400">
                            Énergie: {dataPoint.energyKwh.toFixed(4)} kWh
                          </div>
                        </div>,
                        'Puissance moyenne'
                      ]
                    }}
                    labelFormatter={(label) => `Heure: ${label}`}
                  />
                  <Legend />
                  {/* Plages d'heures creuses du contrat (EJP : heures de pointe), derrière la courbe */}
                  {hasOffpeak && offpeakAreas(detailByDayData[selectedDetailDay]?.data ?? [], detailByDayData[selectedDetailDay]?.date ?? '').map(area => (
                    <ReferenceArea
                      key={`hc-${area.x1}`}
                      x1={area.x1}
                      x2={area.x2}
                      fill={ejpCalendar ? '#FB923C' : isDarkMode ? '#6366F1' : '#A5B4FC'}
                      fillOpacity={isDarkMode ? 0.15 : 0.25}
                      strokeOpacity={0}
                    />
                  ))}
                  <Line
                    type="monotone"
                    dataKey="power"
                    stroke="#3B82F6"
                    strokeWidth={2}
                    dot={{ fill: '#3B82F6', r: 3 }}
                    activeDot={{ r: 6 }}
                    name={`${curveName} (kW)`}
                  />
                  {showDetailWeekComparison && (
                    <Line
                      type="monotone"
                      dataKey="powerWeekAgo"
                      connectNulls
                      stroke="#10B981"
                      strokeWidth={2}
                      strokeDasharray="5 5"
                      dot={false}
                      name="Semaine -1 (kW)"
                    />
                  )}
                  {showDetailYearComparison && (
                    <Line
                      type="monotone"
                      dataKey="powerYearAgo"
                      connectNulls
                      stroke="#F59E0B"
                      strokeWidth={2}
                      strokeDasharray="5 5"
                      dot={false}
                      name="Année -1 (kW)"
                    />
                  )}
                </LineChart>
              </ResponsiveContainer>
              {hasOffpeak && (
                <p className="text-xs text-gray-500 dark:text-gray-400 mt-2 text-center">
                  {ejpCalendar
                    ? `Zones ombrées : heures de pointe, de ${EJP_PEAK_HOURS} les jours EJP`
                    : `Zones ombrées : heures creuses de votre ${offerOffpeakRangesAt ? 'offre' : 'contrat'}`}
                </p>
              )}
            </>
          ) : (
            <div className="flex items-center justify-center h-[468px]">
              <div className="flex flex-col items-center justify-center gap-4 text-center px-6">
                <BarChart3 className="text-gray-400 dark:text-gray-600" size={48} />
                <p className="text-gray-600 dark:text-gray-400">
                  Aucune donnée détaillée disponible pour cette période
                </p>
                {detailDateRange && (
                  <>
                    <p className="text-xs text-gray-500 dark:text-gray-500">
                      Période demandée : du {new Date(detailDateRange.start).toLocaleDateString('fr-FR')} au {new Date(detailDateRange.end).toLocaleDateString('fr-FR')}
                    </p>
                    {(() => {
                      if (!detailDateRange) return null

                      const todayUTC = new Date()
                      const yesterdayUTC = new Date(Date.UTC(
                        todayUTC.getUTCFullYear(),
                        todayUTC.getUTCMonth(),
                        todayUTC.getUTCDate() - 1,
                        0, 0, 0, 0
                      ))

                      const startParts = detailDateRange.start.split('-').map(Number)
                      const startDateUTC = new Date(Date.UTC(startParts[0], startParts[1] - 1, startParts[2], 0, 0, 0, 0))

                      const endParts = detailDateRange.end.split('-').map(Number)
                      const endDateUTC = new Date(Date.UTC(endParts[0], endParts[1] - 1, endParts[2], 0, 0, 0, 0))

                      const isYesterday = (startDateUTC.getTime() <= yesterdayUTC.getTime()) && (yesterdayUTC.getTime() <= endDateUTC.getTime())

                      if (isYesterday) {
                        return (
                          <div className="mt-2 p-3 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg max-w-md">
                            <p className="text-sm text-blue-800 dark:text-blue-200">
                              <strong>Information :</strong> Les données de la veille (J-1) sont disponibles au plus tard à 11h le lendemain. Si vous ne voyez pas encore les données, elles seront mises à jour automatiquement dans les prochaines heures.
                            </p>
                          </div>
                        )
                      }
                      return null
                    })()}
                  </>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Loading overlay */}
        {isLoadingDetail && (
          <div className="absolute inset-0 bg-white/80 dark:bg-gray-900/80 backdrop-blur-sm rounded-lg flex items-center justify-center">
            <div className="flex flex-col items-center justify-center gap-4 p-8">
              <Loader2 className="animate-spin text-primary-600 dark:text-primary-400" size={48} />
              <p className="text-gray-900 dark:text-white font-semibold text-center">
                Chargement des données détaillées...
              </p>
              {detailDateRange && (
                <p className="text-sm text-gray-600 dark:text-gray-400">
                  Du {new Date(detailDateRange.start).toLocaleDateString('fr-FR')} au {new Date(detailDateRange.end).toLocaleDateString('fr-FR')}
                </p>
              )}
            </div>
          </div>
        )}

      </div>
    </div>
  )
}
