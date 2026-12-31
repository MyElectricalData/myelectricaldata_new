import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { TEMPO_DEFAULT_OFFPEAK, offpeakRangesResolver, offpeakFraction } from '@/utils/offpeakHours'
import { tempoApi, type TempoDay } from '@/api/tempo'
import { zenFlexDaysQueryOptions } from '@/api/zen-flex'
import { ZEN_FLEX_OFFPEAK_RANGES, buildZenFlexCalendar, getZenFlexDayPrices, isZenFlexOffer, zenFlexClock, zenFlexDateKey } from '@/utils/zenFlex'
import type { EnergyOffer } from '@/api/energy'
import type { YearlyCost, MonthlyCost, SelectedOfferWithProvider } from '../types/euro.types'
import type { MeasureReading, PDL } from '@/types/api'
import { dedupeLots, getIntervalLength, getReadings, getUnit, readingEnergyWh, readingHours } from '@/utils/enedisMeasure'
import { analysisPeriodBlocks, isDayInRange } from '@/utils/historyRange'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionDetailCache } from './useConsumptionDetailCache'
import { ejpSeasonOf, seasonColorsFetchStart, tempoColorsFetchStart, tempoDayOf } from '@/utils/simulatorCalendar'
import {
  hasPeakDayPrice, isEnercoopTwoSeasonsOffer, seasonalDayPrices, seasonalPeakDays, type SeasonalOffer,
} from '@/utils/simulatorSeasonal'
import { weekendDayPrices, weekendRuleOf } from '@/utils/simulatorWeekend'
import { offerOffpeakRule } from '@/utils/offerOffpeak'
import { ejpOffpeakRanges, summarizeEjpUnknownDays } from '@/utils/ejp'
import { useEjpCalendar } from '@/hooks/useEjpCalendar'
import { gridForDay } from '@/utils/regulatedTariff'

interface UseConsumptionEuroCalcsProps {
  selectedPDL: string | null
  selectedPDLDetails: PDL | undefined
  selectedOffer: SelectedOfferWithProvider | null
  hcHpCalculationTrigger: number
  /** Grilles successives d'une offre au tarif réglementé (MED-284) ; vide ou absent : prix de l'offre à toute date */
  regulatedGrids?: EnergyOffer[]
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
      // Jamais appliqué à un relevé : un jour Tempo sans couleur est exclu du calcul (MED-273)
      return {
        hcPrice: parsePrice(offer.tempo_blue_hc),
        hpPrice: parsePrice(offer.tempo_blue_hp),
        basePrice: 0
      }
    case 'EJP':
      // « hc » porte les heures normales, « hp » les heures de pointe des jours EJP (issue #299)
      return {
        hcPrice: parsePrice(offer.ejp_normal),
        hpPrice: parsePrice(offer.ejp_peak),
        basePrice: parsePrice(offer.ejp_normal)
      }
    case 'SEASONAL':
      // Prix d'hiver : repli de toSeasonalOffer, qui donne le prix de chaque saison (MED-304)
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

// Offre saisonnière à prix numériques (l'API rend des chaînes), pour la règle partagée avec le simulateur (MED-304).
// Un prix d'été absent prend celui de l'hiver, comme avant, plutôt que zéro
const toSeasonalOffer = (offer: EnergyOffer): SeasonalOffer => {
  const winter = getOfferPrices(offer)
  return {
    name: offer.name,
    offer_type: offer.offer_type,
    hc_price_winter: winter.hcPrice,
    hp_price_winter: winter.hpPrice,
    hc_price_summer: parsePrice(offer.hc_price_summer) || winter.hcPrice,
    hp_price_summer: parsePrice(offer.hp_price_summer) || winter.hpPrice,
    peak_day_price: parsePrice(offer.peak_day_price),
  }
}

// Jours Tempo sans couleur d'une période : nombre, premier et dernier jour (YYYY-MM-DD)
const tempoUncoloredSummary = (days: Set<string>) => {
  const sorted = Array.from(days).sort()
  return {
    tempoUncoloredDays: sorted.length,
    ...(sorted.length > 0 ? { tempoUncoloredFirstDay: sorted[0], tempoUncoloredLastDay: sorted[sorted.length - 1] } : {})
  }
}

// Jours sans grille réglementée connue d'une période : nombre, premier et dernier jour (YYYY-MM-DD)
const unknownGridSummary = (days: Set<string>) => {
  const sorted = Array.from(days).sort()
  return {
    unknownGridDays: sorted.length,
    ...(sorted.length > 0 ? { unknownGridFirstDay: sorted[0], unknownGridLastDay: sorted[sorted.length - 1] } : {})
  }
}

export function useConsumptionEuroCalcs({
  selectedPDL,
  selectedPDLDetails,
  selectedOffer,
  // Ignoré : le calcul suit le cache par abonnement (MED-181), plus un compteur posé par la page
  hcHpCalculationTrigger: _hcHpCalculationTrigger,
  regulatedGrids
}: UseConsumptionEuroCalcsProps) {
  // Relevés du cache suivis par abonnement (MED-181) : le calcul suit chaque lot d'un « Récupérer », même tardif
  const detailResponses = useConsumptionDetailCache(selectedPDL)
  const { preset, customDate } = useDatePreferencesStore()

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

  const isTempo = selectedOffer?.offer_type === 'TEMPO'

  // Offre EJP (issue #299) : calendrier d'EDF, null tant qu'il n'est pas arrivé (aucun calcul d'ici là)
  const ejpCalendar = useEjpCalendar(selectedOffer?.offer_type === 'EJP')

  // Offres saisonnières hors Zen Flex (MED-304) : prix de la saison, et pour Enercoop ses propres heures creuses
  const seasonalOffer = useMemo(
    () => (selectedOffer?.offer_type === 'SEASONAL' && !isZenFlex ? toSeasonalOffer(selectedOffer) : null),
    [selectedOffer, isZenFlex]
  )
  const isEnercoop = !!seasonalOffer && isEnercoopTwoSeasonsOffer(seasonalOffer, selectedOffer?.providerName)
  // Prix de jour de pointe (Pointe Mobile) : les jours rouges Tempo servent de jours de pointe
  const hasPeakDays = !!seasonalOffer && hasPeakDayPrice(seasonalOffer)
  // Offres à tarif de week-end (MED-306) : jours au prix réduit et heures creuses, comme au simulateur
  const weekendRule = useMemo(
    () => (selectedOffer ? weekendRuleOf(selectedOffer, selectedOffer.providerName) : null),
    [selectedOffer]
  )
  const offpeakRule = useMemo(() => offerOffpeakRule(selectedOffer), [selectedOffer])

  // Relevés dédoublonnés et périodes analysées, hors du calcul des coûts (MED-273) : la fenêtre des couleurs Tempo
  // en dépend, et le calcul reprend exactement les mêmes périodes
  const prepared = useMemo(() => {
    if (!selectedPDL || !selectedOffer || ejpCalendar === null) return null

    // Zen Flex : grille HC fixée par EDF (13h-18h, 20h-8h), pas celle du contrat Enedis ni ses saisons.
    // Tempo : heures creuses fixes (22h-6h), ni les plages du PDL ni ses saisons ne s'appliquent (MED-293).
    // Enercoop 2 saisons : heures creuses de l'offre, selon la saison, les week-ends et les jours fériés (MED-304)
    // Tarif de week-end : jours réduits entièrement en heures creuses, 23h-6h si le fournisseur les fixe (MED-306).
    // Ces deux règles sont celles de la page kWh (offerOffpeakRule, MED-313)
    const meterRangesAt = offpeakRangesResolver(isTempo ? TEMPO_DEFAULT_OFFPEAK : selectedPDLDetails?.offpeak_hours, { ignoreSeasons: isTempo })
    // EJP : heures normales du calendrier, null pour un jour absent (jamais les plages du compteur, issue #299)
    const offpeakRangesAt = ejpCalendar
      ? (day: string) => ejpOffpeakRanges(day, ejpCalendar)
      : isZenFlex
        ? () => ZEN_FLEX_OFFPEAK_RANGES
        : offpeakRule
          ? (day: string) => offpeakRule.rangesAt(day) ?? meterRangesAt(day)
          : meterRangesAt

    const uniqueReadings: Array<{
      dateKey: string // jour Tempo du relevé (YYYY-MM-DD, journée de 6 h à 6 h heure de Paris, MED-269) pour la couleur
      // jour civil de Paris du relevé (YYYY-MM-DD, début de créneau) : bornes des périodes (MED-38), mois et jours du
      // détail mensuel, plages creuses du jour (MED-269). Égal au jour de l'API pour un horodatage naïf de la passerelle
      day: string
      zenFlexDay?: string // jour civil de Paris du relevé, pour le calendrier Zen Flex
      energyKwh: number
      // part du relevé en heures creuses (0 à 1, au prorata des minutes) ; EJP : en heures normales, null si jour inconnu
      hcShare: number | null
    }> = []

    // Doublons retirés entre les lots du cache, l'heure répétée d'octobre gardée deux fois (MED-308)
    const lots = dedupeLots(detailResponses.map(response => getReadings(response?.data)))
    detailResponses.forEach((response, i) => {
      const data = response?.data
      const unit = getUnit(data) || 'W'
      const intervalLength = getIntervalLength(data) || 'PT30M'

      lots[i].forEach((reading: MeasureReading) => {
        // Énergie du relevé, au pas qui lui est propre (MED-24)
        const energyWh = readingEnergyWh(reading, unit, intervalLength)
        const energyKwh = energyWh / 1000

        // Heure de Paris du relevé pour toutes les offres (MED-269) : les plages creuses du PDL, la grille Zen Flex
        // et la journée Tempo sont à l'heure de Paris, pas à celle du navigateur
        const { hour, minute } = zenFlexClock(reading.date)
        const parisDay = zenFlexDateKey(reading.date)
        // Jour Tempo (6 h-6 h) sur l'heure murale de Paris : un relevé avant 6 h prend la couleur de la veille
        const dateKey = tempoDayOf(`${parisDay}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00`)
        const ranges = offpeakRangesAt(parisDay)
        const hcShare = ranges && offpeakFraction(hour, minute, readingHours(reading, intervalLength) * 60, ranges)

        uniqueReadings.push({
          dateKey,
          day: parisDay,
          ...(isZenFlex ? { zenFlexDay: parisDay } : {}),
          energyKwh,
          hcShare
        })
      })
    })

    if (uniqueReadings.length === 0) return null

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
      // Une période sans relevé n'est ni calculée ni couverte par la fenêtre des couleurs Tempo
      .map(period => ({ ...period, readings: uniqueReadings.filter(r => isDayInRange(r.day, period.start, period.end)) }))
      .filter(period => period.readings.length > 0)

    if (periods.length === 0) return null
    return { periods }
  }, [selectedPDL, selectedPDLDetails?.offpeak_hours, selectedOffer, ejpCalendar, isTempo, isZenFlex, offpeakRule, detailResponses, preset, customDate])

  // Couleurs Tempo depuis la veille du début de la plus ancienne période analysée (MED-273, MED-269 : les relevés
  // de 0 h à 6 h de ce premier jour appartiennent au jour Tempo précédent) jusqu'à aujourd'hui. Une fenêtre fixe de
  // deux ans laissait sans couleur, donc facturés en bleu, les jours d'un cache arrêté tôt.
  // Prix de jour de pointe : dès l'ouverture de la saison en cours, où commence le quota de jours (MED-304)
  const tempoStartDate = useMemo(() => {
    if (!prepared) return null
    const oldestStart = prepared.periods.reduce(
      (min, p) => (p.start.getTime() < min.getTime() ? p.start : min),
      prepared.periods[0].start
    )
    const oldestStartDay = oldestStart.toISOString().slice(0, 10)
    return hasPeakDays ? seasonColorsFetchStart(oldestStartDay) : tempoColorsFetchStart(oldestStartDay)
  }, [prepared, hasPeakDays])
  const tempoEndDate = new Date().toISOString().split('T')[0]

  // Fetch Tempo days if offer is TEMPO type, or seasonal with a peak day price
  const tempoQueryEnabled = (isTempo || hasPeakDays) && !!tempoStartDate
  const tempoQuery = useQuery({
    queryKey: ['tempo-days', tempoStartDate, tempoEndDate],
    queryFn: () => tempoApi.getDays(tempoStartDate ?? undefined, tempoEndDate),
    enabled: tempoQueryEnabled,
    staleTime: 24 * 60 * 60 * 1000, // 24 hours - tempo data doesn't change for past days
  })
  const tempoResponse = tempoQuery.data
  // Couleurs pas encore arrivées : aucun calcul, plutôt que des jours signalés à tort (une erreur ou une réponse
  // sans couleur n'est pas une attente : ses jours sont signalés non chiffrables). Une requête désactivée reste
  // isPending en React Query v5 : la garde porte sur la requête active seulement, jamais sur isPending seul
  const tempoColorsPending = tempoQueryEnabled && tempoQuery.isPending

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

  // Jours de pointe sur tout le calendrier chargé, et non période par période : le quota d'Enercoop compte aussi les
  // jours sans relevé et ne repart pas de zéro quand une saison est coupée entre les deux périodes (MED-304)
  const peakDays = useMemo(
    () => (seasonalOffer
      ? seasonalPeakDays(seasonalOffer, isEnercoop, tempoColorMap.keys(), day => tempoColorMap.get(day))
      : new Set<string>()),
    [seasonalOffer, isEnercoop, tempoColorMap]
  )

  // Calculate costs from detailed consumption data
  const yearlyCosts = useMemo((): YearlyCost[] => {
    if (!selectedOffer || !prepared || tempoColorsPending) {
      return []
    }

    const defaultPrices = getOfferPrices(selectedOffer)
    const subscriptionMonthly = parsePrice(selectedOffer.subscription_price)

    // Tarif réglementé (MED-284) : grille en vigueur chaque jour civil de Paris, cherchée une fois par jour. Un jour
    // sans grille connue garde les prix de l'offre choisie, et il est signalé
    const isRegulated = !!regulatedGrids && regulatedGrids.length > 0
    const gridsByDay = new Map<string, EnergyOffer | null>()
    const gridOfDay = (day: string): EnergyOffer | null => {
      let grid = gridsByDay.get(day)
      if (grid === undefined) {
        grid = gridForDay(regulatedGrids ?? [], day)
        gridsByDay.set(day, grid)
      }
      return grid
    }

    const dayLabel = (date: Date) => date.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

    const result = prepared.periods.map(period => {
      const periodReadings = period.readings
      // Jours avec relevés absents du calendrier Zen Flex : facturés au prix Éco, comptés pour l'affichage
      const zenFlexUnknownDays = new Set<string>()
      // Jours sans couleur Tempo (MED-273) : non chiffrables, exclus des euros, des kWh et des jours couverts.
      // Prix de jour de pointe : les seuls jours de novembre à mars, il n'y a pas de jour rouge l'été (MED-304)
      const tempoUncoloredDays = new Set<string>()
      // Jours avec relevés chiffrés sans grille réglementée connue (MED-284)
      const unknownGridDays = new Set<string>()
      // Jours absents du calendrier EJP (issue #299) : non chiffrables, exclus comme un jour Tempo sans couleur
      const ejpUnknownDays = new Set<string>()

      // Group by month
      const monthlyData: Record<string, {
        hcKwh: number
        hpKwh: number
        hcCost: number
        hpCost: number
        daysWithData: Set<string>
      }> = {}

      periodReadings.forEach(reading => {
        // Mois et jour de Paris (MED-269), pas ceux du fuseau du navigateur
        const monthKey = reading.day.slice(0, 7)
        const dayKey = reading.day
        if (reading.hcShare === null) {
          ejpUnknownDays.add(dayKey)
          return
        }

        // Get the price for this reading
        let hcPrice = defaultPrices.hcPrice
        let hpPrice = defaultPrices.hpPrice
        // La couleur Tempo suit la journée de 6 h à 6 h (dateKey), la grille le jour civil (dayKey)
        const grid = isRegulated ? gridOfDay(dayKey) : null
        if (isTempo) {
          const tempoColor = tempoColorMap.get(reading.dateKey)
          if (!tempoColor) {
            // Jour Tempo sans couleur (cache plus ancien que le calendrier, requête en échec) : non chiffrable,
            // comme au simulateur (MED-264), plutôt que facturé en bleu sans le dire
            tempoUncoloredDays.add(reading.dateKey)
            return
          }
          const tempoPrices = getTempoPrices(grid ?? selectedOffer, tempoColor)
          hcPrice = tempoPrices.hcPrice
          hpPrice = tempoPrices.hpPrice
        } else if (seasonalOffer) {
          // Prix de la saison et du jour de pointe au jour civil de Paris, comme au simulateur (MED-304)
          if (hasPeakDays && ejpSeasonOf(dayKey) !== null && !tempoColorMap.has(dayKey)) {
            tempoUncoloredDays.add(dayKey)
            return
          }
          const seasonalPrices = seasonalDayPrices(seasonalOffer, dayKey, { isEnercoop, isPeakDay: peakDays.has(dayKey) })
          hcPrice = seasonalPrices.hcPrice
          hpPrice = seasonalPrices.hpPrice
        } else if (weekendRule) {
          const weekendPrices = weekendDayPrices(selectedOffer, weekendRule, dayKey)
          hcPrice = weekendPrices.hcPrice
          hpPrice = weekendPrices.hpPrice
        } else if (grid) {
          const gridPrices = getOfferPrices(grid)
          hcPrice = gridPrices.hcPrice
          hpPrice = gridPrices.hpPrice
        }
        // Après l'exclusion des jours Tempo sans couleur : un jour non chiffré n'est pas un jour sans grille
        if (isRegulated && !grid) unknownGridDays.add(dayKey)

        if (!monthlyData[monthKey]) {
          monthlyData[monthKey] = {
            hcKwh: 0,
            hpKwh: 0,
            hcCost: 0,
            hpCost: 0,
            daysWithData: new Set(),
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

        // Tempo, Zen Flex, offres saisonnières, à tarif de week-end et tarif réglementé : coûts calculés relevé par relevé (prix du jour)
        // Autres types : calculés ici
        const pricedPerReading = isTempo || isZenFlex || isRegulated || !!seasonalOffer || !!weekendRule
        const hcCost = pricedPerReading ? data.hcCost : data.hcKwh * defaultPrices.hcPrice
        const hpCost = pricedPerReading ? data.hpCost : data.hpKwh * defaultPrices.hpPrice
        const consumptionCost = hcCost + hpCost

        // Subscription cost for the month (prorated for partial months)
        const daysInMonth = new Date(parseInt(monthKey.split('-')[0]), parseInt(monthKey.split('-')[1]), 0).getDate()
        // Tarif réglementé : même prorata, chaque jour à l'abonnement de sa grille
        const subscriptionCost = isRegulated
          ? Array.from(data.daysWithData).reduce(
              (sum, day) => sum + parsePrice((gridOfDay(day) ?? selectedOffer).subscription_price) / daysInMonth, 0)
          : (data.daysWithData.size / daysInMonth) * subscriptionMonthly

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
        ...(isZenFlex ? { zenFlexUnknownDays: zenFlexUnknownDays.size } : {}),
        ...(isTempo || hasPeakDays ? tempoUncoloredSummary(tempoUncoloredDays) : {}),
        ...(ejpUnknownDays.size > 0 ? { ejpUnknownDays: summarizeEjpUnknownDays(ejpUnknownDays) } : {}),
        ...(isRegulated ? unknownGridSummary(unknownGridDays) : {})
      }
    }) // Période gardée même entièrement sans couleur Tempo : le bandeau dit pourquoi elle est à zéro

    return result
  }, [selectedOffer, regulatedGrids, prepared, tempoColorsPending, isTempo, tempoColorMap, isZenFlex, zenFlexCalendar, seasonalOffer, isEnercoop, hasPeakDays, peakDays, weekendRule])

  return {
    yearlyCosts
  }
}
