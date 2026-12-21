import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { offpeakRangesResolver, offpeakFraction } from '@/utils/offpeakHours'
import { tempoApi, type TempoDay } from '@/api/tempo'
import { zenFlexDaysQueryOptions } from '@/api/zen-flex'
import { ZEN_FLEX_OFFPEAK_RANGES, buildZenFlexCalendar, getZenFlexDayPrices, isZenFlexOffer, zenFlexClock, zenFlexDateKey } from '@/utils/zenFlex'
import type { EnergyOffer } from '@/api/energy'
import type { YearlyCost, MonthlyCost, SelectedOfferWithProvider } from '../types/euro.types'
import type { MeasureReading, PDL } from '@/types/api'
import { getIntervalLength, getReadings, getUnit, hasReadings, readingEnergyWh, readingHours } from '@/utils/enedisMeasure'
import { analysisPeriodBlocks, isDayInRange } from '@/utils/historyRange'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionDetailCache } from './useConsumptionDetailCache'
import { tempoColorsFetchStart, tempoDayOf } from '@/utils/simulatorCalendar'

interface UseConsumptionEuroCalcsProps {
  selectedPDL: string | null
  selectedPDLDetails: PDL | undefined
  selectedOffer: SelectedOfferWithProvider | null
  hcHpCalculationTrigger: number
}

// Parse price that may be string (Decimal) or number
const parsePrice = (price: number | string | undefined | null): number => {
  if (price === undefined || price === null) return 0
  const numPrice = typeof price === 'string' ? parseFloat(price) : price
  return isNaN(numPrice) ? 0 : numPrice
}

// Get Tempo prices for a specific day color
const getTempoPrices = (offer: EnergyOffer, color: 'BLUE' | 'WHITE' | 'RED'): { hcPrice: number; hpPrice: number } => {
  switch (color) {
    case 'BLUE':
      return {
        hcPrice: parsePrice(offer.tempo_blue_hc),
        hpPrice: parsePrice(offer.tempo_blue_hp)
      }
    case 'WHITE':
      return {
        hcPrice: parsePrice(offer.tempo_white_hc),
        hpPrice: parsePrice(offer.tempo_white_hp)
      }
    case 'RED':
      return {
        hcPrice: parsePrice(offer.tempo_red_hc),
        hpPrice: parsePrice(offer.tempo_red_hp)
      }
  }
}

// Get the appropriate price based on offer type (for non-Tempo offers)
const getOfferPrices = (offer: EnergyOffer | null): { hcPrice: number; hpPrice: number; basePrice: number } => {
  if (!offer) return { hcPrice: 0, hpPrice: 0, basePrice: 0 }

  const offerType = offer.offer_type

  switch (offerType) {
    case 'BASE':
      return {
        hcPrice: parsePrice(offer.base_price),
        hpPrice: parsePrice(offer.base_price),
        basePrice: parsePrice(offer.base_price)
      }
    case 'HC_HP':
      return {
        hcPrice: parsePrice(offer.hc_price),
        hpPrice: parsePrice(offer.hp_price),
        basePrice: 0
      }
    case 'TEMPO':
      // Default to blue for fallback (when no tempo data available)
      return {
        hcPrice: parsePrice(offer.tempo_blue_hc),
        hpPrice: parsePrice(offer.tempo_blue_hp),
        basePrice: 0
      }
    case 'EJP':
      // Use normal price for most days
      return {
        hcPrice: parsePrice(offer.ejp_normal),
        hpPrice: parsePrice(offer.ejp_normal),
        basePrice: parsePrice(offer.ejp_normal)
      }
    case 'WEEKEND':
      // Use weekday prices as default
      return {
        hcPrice: parsePrice(offer.hc_price),
        hpPrice: parsePrice(offer.hp_price),
        basePrice: parsePrice(offer.base_price)
      }
    case 'SEASONAL':
      // Use winter prices as default (higher)
      return {
        hcPrice: parsePrice(offer.hc_price_winter) || parsePrice(offer.hc_price),
        hpPrice: parsePrice(offer.hp_price_winter) || parsePrice(offer.hp_price),
        basePrice: 0
      }
    default:
      return {
        hcPrice: parsePrice(offer.hc_price) || parsePrice(offer.base_price),
        hpPrice: parsePrice(offer.hp_price) || parsePrice(offer.base_price),
        basePrice: parsePrice(offer.base_price)
      }
  }
}

export function useConsumptionEuroCalcs({
  selectedPDL,
  selectedPDLDetails,
  selectedOffer,
  // Ignoré : le calcul suit le cache par abonnement (MED-181), plus un compteur posé par la page
  hcHpCalculationTrigger: _hcHpCalculationTrigger
}: UseConsumptionEuroCalcsProps) {
  // Relevés du cache suivis par abonnement (MED-181) : le calcul suit chaque lot d'un « Récupérer », même tardif
  const detailResponses = useConsumptionDetailCache(selectedPDL)
  const { preset, customDate } = useDatePreferencesStore()

  // Couleurs Tempo des deux dernières années, plus la veille du premier jour (MED-269) : les relevés de 0 h à 6 h
  // de ce premier jour appartiennent au jour Tempo précédent
  const tempoDateRange = useMemo(() => {
    const endDate = new Date()
    const startDate = new Date()
    startDate.setFullYear(startDate.getFullYear() - 2)
    return {
      startDate: tempoColorsFetchStart(startDate.toISOString().split('T')[0]),
      endDate: endDate.toISOString().split('T')[0]
    }
  }, [])

  // Fetch Tempo days if offer is TEMPO type
  const { data: tempoResponse } = useQuery({
    queryKey: ['tempo-days', tempoDateRange.startDate, tempoDateRange.endDate],
    queryFn: () => tempoApi.getDays(tempoDateRange.startDate, tempoDateRange.endDate),
    enabled: selectedOffer?.offer_type === 'TEMPO',
    staleTime: 24 * 60 * 60 * 1000, // 24 hours - tempo data doesn't change for past days
  })

  // Calendrier Zen Flex (MED-33) : offre typée ZEN_FLEX ou nommée « Option Flex » (les offres de prod sont SEASONAL)
  const isZenFlex = isZenFlexOffer(selectedOffer)
  // Calendrier entier (lancement de l'offre le 01/11/2023 à demain, défauts de l'API) et non les deux dernières
  // années : les périodes calculées s'arrêtent au dernier relevé, qui peut être plus ancien qu'aujourd'hui
  const { data: zenFlexResponse } = useQuery({
    ...zenFlexDaysQueryOptions(),
    enabled: isZenFlex,
  })
  const zenFlexCalendar = useMemo(
    () => buildZenFlexCalendar(zenFlexResponse?.success && Array.isArray(zenFlexResponse.data) ? zenFlexResponse.data : []),
    [zenFlexResponse]
  )

  // Create a map of date -> tempo color for quick lookup
  const tempoColorMap = useMemo(() => {
    const map = new Map<string, 'BLUE' | 'WHITE' | 'RED'>()
    if (tempoResponse?.success && Array.isArray(tempoResponse.data)) {
      (tempoResponse.data as TempoDay[]).forEach(day => {
        map.set(day.date, day.color)
      })
    }
    return map
  }, [tempoResponse])

  // Calculate costs from detailed consumption data
  const yearlyCosts = useMemo((): YearlyCost[] => {
    if (!selectedPDL || !selectedOffer) {
      return []
    }

    const isTempo = selectedOffer.offer_type === 'TEMPO'
    // Zen Flex : grille HC fixée par EDF (13h-18h, 20h-8h), pas celle du contrat Enedis ni ses saisons.
    // Tempo : heures creuses fixes, les plages saisonnières ne s'appliquent pas
    const offpeakRangesAt = isZenFlex
      ? () => ZEN_FLEX_OFFPEAK_RANGES
      : offpeakRangesResolver(selectedPDLDetails?.offpeak_hours, { ignoreSeasons: isTempo })
    const defaultPrices = getOfferPrices(selectedOffer)
    const subscriptionMonthly = parsePrice(selectedOffer.subscription_price)

    const allReadings: Array<{
      date: Date
      dateKey: string // jour Tempo du relevé (YYYY-MM-DD, journée de 6 h à 6 h heure de Paris, MED-269) pour la couleur
      day: string // jour du relevé (YYYY-MM-DD de l'API, début de créneau) : bornes des périodes (MED-38)
      parisDay: string // jour civil de Paris du relevé (MED-269) : mois et jours comptés du détail mensuel
      zenFlexDay?: string // jour civil de Paris du relevé, pour le calendrier Zen Flex
      energyKwh: number
      hcShare: number // part du relevé en heures creuses (0 à 1, au prorata des minutes)
    }> = []

    detailResponses.forEach((response) => {
      const data = response?.data

      if (!hasReadings(data)) return

      const readings = getReadings(data)
      const unit = getUnit(data) || 'W'
      const intervalLength = getIntervalLength(data) || 'PT30M'

      readings.forEach((reading: MeasureReading) => {
        if (!reading.date || Number.isNaN(reading.value)) return

        const dateTimeStr = reading.date.includes('T')
          ? reading.date
          : reading.date.replace(' ', 'T')
        const apiDateTime = new Date(dateTimeStr)

        // Énergie du relevé, au pas qui lui est propre (MED-24)
        const energyWh = readingEnergyWh(reading, unit, intervalLength)
        const energyKwh = energyWh / 1000

        // Heure de Paris du relevé pour toutes les offres (MED-269) : les plages creuses du PDL, la grille Zen Flex
        // et la journée Tempo sont à l'heure de Paris, pas à celle du navigateur
        const { hour, minute } = zenFlexClock(reading.date)
        const parisDay = zenFlexDateKey(reading.date)
        // Jour Tempo (6 h-6 h) sur l'heure murale de Paris : un relevé avant 6 h prend la couleur de la veille
        const dateKey = tempoDayOf(`${parisDay}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00`)
        const hcShare = offpeakFraction(hour, minute, readingHours(reading, intervalLength) * 60, offpeakRangesAt(dateTimeStr))

        allReadings.push({
          date: apiDateTime,
          dateKey,
          day: dateTimeStr.slice(0, 10),
          parisDay,
          ...(isZenFlex ? { zenFlexDay: parisDay } : {}),
          energyKwh,
          hcShare
        })
      })
    })

    if (allReadings.length === 0) return []

    // Remove duplicates
    const uniqueReadingsMap = new Map<string, (typeof allReadings)[number]>()
    allReadings.forEach(reading => {
      const key = reading.date.toISOString()
      if (!uniqueReadingsMap.has(key)) {
        uniqueReadingsMap.set(key, reading)
      }
    })

    const uniqueReadings = Array.from(uniqueReadingsMap.values())
    // Bornes au JOUR des relevés (minuit UTC), reduce et non Math.max(...) : six ans de courbe dépassent la
    // limite d'arguments de Safari (MED-64)
    const mostRecentDay = uniqueReadings.reduce((max, r) => r.day > max ? r.day : max, uniqueReadings[0].day)
    const oldestDay = uniqueReadings.reduce((min, r) => r.day < min ? r.day : min, uniqueReadings[0].day)

    // Période courante et précédente selon la période d'analyse (MED-38) : en année glissante, les deux
    // dernières années de 365 jours ; sinon la période entamée et la période complète d'avant. Comparaison
    // au jour (fins incluses, jours calendaires entiers, MED-127).
    const periods = analysisPeriodBlocks(
      preset,
      customDate,
      new Date(`${mostRecentDay}T00:00:00.000Z`),
      new Date(`${oldestDay}T00:00:00.000Z`)
    ).slice(0, 2).map(({ start, end, label }) => ({ start, end, label }))

    const dayLabel = (date: Date) => date.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

    const result = periods.map(period => {
      const periodReadings = uniqueReadings.filter(r => isDayInRange(r.day, period.start, period.end))
      // Jours avec relevés absents du calendrier Zen Flex : facturés au prix Éco, comptés pour l'affichage
      const zenFlexUnknownDays = new Set<string>()

      // Group by month
      const monthlyData: Record<string, {
        hcKwh: number
        hpKwh: number
        hcCost: number
        hpCost: number
        daysWithData: Set<string>
        // For tempo statistics
        blueKwh: number
        whiteKwh: number
        redKwh: number
        unknownKwh: number
      }> = {}

      periodReadings.forEach(reading => {
        // Mois et jour de Paris (MED-269), pas ceux du fuseau du navigateur
        const monthKey = reading.parisDay.slice(0, 7)
        const dayKey = reading.parisDay

        if (!monthlyData[monthKey]) {
          monthlyData[monthKey] = {
            hcKwh: 0,
            hpKwh: 0,
            hcCost: 0,
            hpCost: 0,
            daysWithData: new Set(),
            blueKwh: 0,
            whiteKwh: 0,
            redKwh: 0,
            unknownKwh: 0
          }
        }

        // Get the price for this reading
        let hcPrice = defaultPrices.hcPrice
        let hpPrice = defaultPrices.hpPrice

        if (isTempo) {
          const tempoColor = tempoColorMap.get(reading.dateKey)
          if (tempoColor) {
            const tempoPrices = getTempoPrices(selectedOffer, tempoColor)
            hcPrice = tempoPrices.hcPrice
            hpPrice = tempoPrices.hpPrice

            // Track kWh by tempo color
            if (tempoColor === 'BLUE') {
              monthlyData[monthKey].blueKwh += reading.energyKwh
            } else if (tempoColor === 'WHITE') {
              monthlyData[monthKey].whiteKwh += reading.energyKwh
            } else if (tempoColor === 'RED') {
              monthlyData[monthKey].redKwh += reading.energyKwh
            }
          } else {
            // No tempo data for this day, use blue as default
            monthlyData[monthKey].unknownKwh += reading.energyKwh
          }
        }

        if (isZenFlex && reading.zenFlexDay) {
          // Jour Sobriété au prix Sobriété, Éco et Bonus au prix Éco, jour inconnu au prix Éco
          const zenFlexPrices = getZenFlexDayPrices(selectedOffer, zenFlexCalendar.get(reading.zenFlexDay))
          hcPrice = zenFlexPrices.hcPrice
          hpPrice = zenFlexPrices.hpPrice
          if (!zenFlexPrices.known) zenFlexUnknownDays.add(reading.zenFlexDay)
        }

        const hcKwh = reading.energyKwh * reading.hcShare
        const hpKwh = reading.energyKwh - hcKwh
        monthlyData[monthKey].hcKwh += hcKwh
        monthlyData[monthKey].hcCost += hcKwh * hcPrice
        monthlyData[monthKey].hpKwh += hpKwh
        monthlyData[monthKey].hpCost += hpKwh * hpPrice
        monthlyData[monthKey].daysWithData.add(dayKey)
      })

      // Calculate costs for each month (including partial months)
      const months: MonthlyCost[] = Object.keys(monthlyData).sort().map(monthKey => {
        const data = monthlyData[monthKey]
        const totalKwh = data.hcKwh + data.hpKwh

        // Tempo et Zen Flex : coûts calculés relevé par relevé (prix du jour)
        // Autres types : calculés ici
        const pricedPerReading = isTempo || isZenFlex
        const hcCost = pricedPerReading ? data.hcCost : data.hcKwh * defaultPrices.hcPrice
        const hpCost = pricedPerReading ? data.hpCost : data.hpKwh * defaultPrices.hpPrice
        const consumptionCost = hcCost + hpCost

        // Subscription cost for the month (prorated for partial months)
        const daysInMonth = new Date(parseInt(monthKey.split('-')[0]), parseInt(monthKey.split('-')[1]), 0).getDate()
        const subscriptionCost = (data.daysWithData.size / daysInMonth) * subscriptionMonthly

        return {
          month: monthKey,
          monthLabel: new Date(monthKey + '-01').toLocaleDateString('fr-FR', { month: 'short', year: 'numeric', timeZone: 'UTC' }),
          totalKwh,
          hcKwh: data.hcKwh,
          hpKwh: data.hpKwh,
          consumptionCost,
          subscriptionCost,
          totalCost: consumptionCost + subscriptionCost,
          hcCost,
          hpCost,
          daysWithData: data.daysWithData.size
        }
      })

      // Calculate totals
      const totalKwh = months.reduce((sum, m) => sum + m.totalKwh, 0)
      const hcKwh = months.reduce((sum, m) => sum + m.hcKwh, 0)
      const hpKwh = months.reduce((sum, m) => sum + m.hpKwh, 0)
      const consumptionCost = months.reduce((sum, m) => sum + m.consumptionCost, 0)
      const subscriptionCost = months.reduce((sum, m) => sum + m.subscriptionCost, 0)
      const hcCost = months.reduce((sum, m) => sum + m.hcCost, 0)
      const hpCost = months.reduce((sum, m) => sum + m.hpCost, 0)
      const totalCost = consumptionCost + subscriptionCost
      // Moyennes sur les jours couverts : une période du 14 nov. au 13 nov. touche 13 mois du calendrier
      // (deux mois partiels) mais ne compte que 12 mois de données
      const days = months.reduce((sum, m) => sum + m.daysWithData, 0)
      const MONTH_DAYS = 365.25 / 12

      return {
        year: period.label,
        periodLabel: `${dayLabel(period.start)} - ${dayLabel(period.end)}`,
        months,
        totalKwh,
        hcKwh,
        hpKwh,
        totalCost,
        consumptionCost,
        subscriptionCost,
        hcCost,
        hpCost,
        days,
        avgDailyCost: days > 0 ? totalCost / days : 0,
        avgMonthlyCost: days > 0 ? (totalCost / days) * MONTH_DAYS : 0,
        avgMonthlyKwh: days > 0 ? (totalKwh / days) * MONTH_DAYS : 0,
        ...(isZenFlex ? { zenFlexUnknownDays: zenFlexUnknownDays.size } : {})
      }
    }).filter(p => p.months.length >= 1) // Include periods with at least 1 month of data

    return result
  }, [selectedPDL, selectedPDLDetails?.offpeak_hours, selectedOffer, detailResponses, tempoColorMap, preset, customDate, isZenFlex, zenFlexCalendar])

  return {
    yearlyCosts
  }
}
