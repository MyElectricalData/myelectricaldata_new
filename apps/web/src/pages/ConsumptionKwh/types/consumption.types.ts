import type { EjpUnknownDays } from '@/utils/ejp'
import type { OfferWithProvider } from '@/utils/offerOffpeak'
import type { EnedisMeasure, PDL } from '@/types/api'

// Date range type
export interface DateRange {
  start: string
  end: string
}

// Loading progress
export interface LoadingProgress {
  current: number
  total: number
  currentRange: string
}

// Chart data types
export interface ChartDataPoint {
  date: string
  value: number
  hc?: number
  hp?: number
  year?: number
  month?: string
}

export interface PowerDataPoint {
  date: string
  value: number
}

export interface DetailDataPoint {
  date: string
  time: string
  value: number
  isHc?: boolean
}

export interface HcHpData {
  hc: number
  hp: number
  total: number
  percentHc: number
  percentHp: number
}

export interface YearlyData {
  year: number
  total: number
  hc?: number
  hp?: number
  percentHc?: number
  percentHp?: number
}

export interface MonthlyHcHpData {
  month: string
  hc: number
  hp: number
  total: number
}

// API response types
export interface ConsumptionResponse {
  success: boolean
  data?: any
  error?: string
  message?: string
}

// Réponses de mesure Enedis (format 2026, cf. EnedisMeasure)
export type ConsumptionAPIResponse = EnedisMeasure

export type MaxPowerAPIResponse = EnedisMeasure

export type DetailAPIResponse = EnedisMeasure

// Component props types
export interface PDLSelectorProps {
  pdls: PDL[]
  activePdls: PDL[]
  selectedPDL: string
  selectedPDLDetails: PDL | undefined
  onPDLSelect: (value: string) => void
  onFetchData: () => void
  onClearCache: () => void
  isClearingCache: boolean
  isLoading: boolean
  isLoadingDetailed: boolean
  isLoadingDaily: boolean
  hasAttemptedAutoLoad: boolean
}

export interface LoadingProgressProps {
  isLoadingDaily: boolean
  isLoadingDetailed: boolean
  dailyLoadingComplete: boolean
  powerLoadingComplete: boolean
  loadingProgress: LoadingProgress
  hcHpCalculationComplete: boolean
  hcHpCalculationTrigger: number
  allLoadingComplete: boolean
}

export interface YearlyConsumptionProps {
  yearConsumptions: YearlyData[]
  selectedHcHpPeriod: number
  setSelectedHcHpPeriod: (value: number) => void
  showYearComparison: boolean
  setShowYearComparison: (value: boolean) => void
  isStatsSectionExpanded: boolean
  setIsStatsSectionExpanded: (value: boolean) => void
  isDarkMode: boolean
}

// Une période de la répartition HC/HP (hcHpByYear de useConsumptionCalcs)
export interface HcHpPeriodData {
  /** Plage de dates « 13 oct. 2025 - 12 oct. 2026 » : clé React et export JSON */
  year: string
  /** Libellé de la période, le même que les cartes annuelles : « 2025-2026 », « 2026 » (MED-184) */
  periodLabel: string
  startDate: Date
  endDate: Date
  /** PDL en EJP : heures normales */
  hcKwh: number
  /** PDL en EJP : heures de pointe */
  hpKwh: number
  totalKwh: number
  /** PDL en EJP : jours absents du calendrier, exclus des kWh */
  unknownDays?: EjpUnknownDays
}

export interface HcHpDistributionProps {
  hcHpByYear: HcHpPeriodData[]
  selectedPDLDetails: any
  /** Offre choisie pour le PDL : elle peut imposer ses heures creuses (Zen Flex MED-237, week-end et saisons MED-313) */
  selectedOffer?: OfferWithProvider | null
}

export interface AnnualCurveProps {
  chartData: ChartDataPoint[]
  onExportJSON: () => void
  isChartsExpanded: boolean
  setIsChartsExpanded: (value: boolean) => void
  isDarkMode: boolean
}

export interface DetailedLoadCurveProps {
  detailChartData: DetailDataPoint[]
  detailHcHpChartData: DetailDataPoint[]
  selectedDetailDay: number
  setSelectedDetailDay: (value: number) => void
  detailWeekOffset: number
  setDetailWeekOffset: (value: number) => void
  viewMonth: Date
  setViewMonth: (value: Date) => void
  showDatePicker: boolean
  setShowDatePicker: (value: boolean) => void
  showDetailYearComparison: boolean
  setShowDetailYearComparison: (value: boolean) => void
  showDetailWeekComparison: boolean
  setShowDetailWeekComparison: (value: boolean) => void
  dateRange: DateRange | null
  detailDateRange: DateRange | null
  isDetailSectionExpanded: boolean
  setIsDetailSectionExpanded: (value: boolean) => void
  isDarkMode: boolean
  selectedPDLDetails: PDL | undefined
}

export interface MonthlyHcHpProps {
  monthlyHcHpData: Record<number, MonthlyHcHpData[]>
  selectedMonthlyHcHpYear: number
  setSelectedMonthlyHcHpYear: (value: number) => void
  isDarkMode: boolean
}

export interface PowerPeaksProps {
  powerChartData: PowerDataPoint[]
  selectedPowerYear: number
  setSelectedPowerYear: (value: number) => void
  isPowerSectionExpanded: boolean
  setIsPowerSectionExpanded: (value: boolean) => void
  isDarkMode: boolean
}

export interface InfoBlockProps {
  dataLimitWarning: string | null
}

export interface ConfirmModalProps {
  showConfirmModal: boolean
  setShowConfirmModal: (value: boolean) => void
  confirmClearCache: () => void
}