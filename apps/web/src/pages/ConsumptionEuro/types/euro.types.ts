import type { EjpUnknownDays } from '@/utils/ejp'
import type { EnergyOffer } from '@/api/energy'

// Date range type
export interface DateRange {
  start: string
  end: string
}

// Cost calculation result per period
export interface PeriodCost {
  periodLabel: string
  startDate: Date
  endDate: Date
  // Consumption in kWh
  totalKwh: number
  hcKwh: number
  hpKwh: number
  // Costs in euros
  consumptionCost: number // Cost of energy consumed
  subscriptionCost: number // Monthly subscription prorated
  totalCost: number // Total cost
  // Breakdown
  hcCost: number
  hpCost: number
  // Metadata
  daysInPeriod: number
  monthsInPeriod: number
}

// Monthly cost breakdown
export interface MonthlyCost {
  month: string // YYYY-MM
  monthLabel: string // "janv. 2024"
  // Consumption in kWh
  totalKwh: number
  hcKwh: number
  hpKwh: number
  // Costs in euros
  consumptionCost: number
  subscriptionCost: number
  totalCost: number
  // Breakdown
  hcCost: number
  hpCost: number
  // Days with data
  daysWithData: number
}

// Yearly cost summary
export interface YearlyCost {
  year: string
  periodLabel: string
  months: MonthlyCost[]
  // Totals
  totalKwh: number
  hcKwh: number
  hpKwh: number
  totalCost: number
  consumptionCost: number
  subscriptionCost: number
  hcCost: number
  hpCost: number
  // Comparison data
  /** Jours couverts par des données (une année complète = 365 ou 366) */
  days: number
  /** Coût moyen par jour couvert */
  avgDailyCost: number
  /** Coût moyen d'un mois de 30,44 jours (365,25 / 12), calculé sur les jours couverts */
  avgMonthlyCost: number
  avgMonthlyKwh: number
  // Zen Flex (MED-33) : jours avec relevés absents du calendrier EDF, facturés au prix Éco
  zenFlexUnknownDays?: number
  // Tempo (MED-273) et prix de jour de pointe (MED-304) : jours sans couleur, exclus des euros, des kWh et des jours
  // couverts (non chiffrables), avec le premier et le dernier (YYYY-MM-DD) ; posé à 0 pour toute période de ces offres
  tempoUncoloredDays?: number
  tempoUncoloredFirstDay?: string
  tempoUncoloredLastDay?: string
  // EJP (issue #299) : jours absents du calendrier d'EDF, exclus des euros, des kWh et des jours couverts
  ejpUnknownDays?: EjpUnknownDays
  // Tarif réglementé (MED-284) : jours chiffrés sans grille connue, au prix de l'offre choisie, avec le premier et le
  // dernier (YYYY-MM-DD) ; posé à 0 pour toute période au tarif réglementé
  unknownGridDays?: number
  unknownGridFirstDay?: string
  unknownGridLastDay?: string
}

// Chart data point for cost visualization
export interface CostChartDataPoint {
  month: string
  monthLabel: string
  cost: number
  consumption: number
  hcCost?: number
  hpCost?: number
  subscription?: number
}

// Selected offer with provider info
export interface SelectedOfferWithProvider extends EnergyOffer {
  providerName?: string
}

// Props for cost components
export interface EuroCostCardsProps {
  yearlyCosts: YearlyCost[]
  selectedOffer: SelectedOfferWithProvider | null
  isLoading: boolean
}

export interface EuroYearlyChartProps {
  yearlyCosts: YearlyCost[]
  isDarkMode: boolean
}

export interface EuroMonthlyBreakdownProps {
  yearlyCosts: YearlyCost[]
  selectedOffer: SelectedOfferWithProvider | null
  isDarkMode: boolean
}
