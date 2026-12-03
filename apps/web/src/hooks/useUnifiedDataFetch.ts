import { useCallback } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { enedisApi } from '@/api/enedis'
import { logger } from '@/utils/logger'
import { buildMeasure, getIntervalLength, getReadings, getUnit, mergeMeasures } from '@/utils/enedisMeasure'
import { toast } from '@/stores/notificationStore'
import type { ErrorDetail, MeasureReading, PDL } from '@/types/api'
import { useDataFetchStore } from '@/stores/dataFetchStore'
import { useCacheBroadcast } from './useCacheBroadcast'
import { historyStartDate, oldestLocalDate, type LocalSyncStatus } from '@/utils/historyRange'
import { loadLocalSyncStatus } from '@/utils/localSyncStatus'

interface UseUnifiedDataFetchParams {
  selectedPDL: string
  selectedPDLDetails: PDL | undefined
  allPDLs: PDL[]
  /** Context de la page pour déterminer quelles données récupérer */
  pageContext: 'consumption' | 'production' | 'all'
}


export interface FetchAllDataOptions {
  /** Récupération de fond (rafraîchissement automatique du mode client, MED-68) : aucun toast */
  silent?: boolean
}

const noop = () => undefined
const silentToast = { success: noop, error: noop, warning: noop, info: noop, loading: () => '', dismiss: noop }

/** Réponse d'une route de mesure de la passerelle (APIResponse, `error` aussi présent sur un succès partiel) */
interface SeriesResponse {
  success?: boolean
  data?: unknown
  error?: ErrorDetail | null
}

const pad2 = (n: number) => String(n).padStart(2, '0')

/**
 * Heure de reprise (`retry_at`, UTC) à l'heure LOCALE de l'utilisateur : « 08h00 », ou « le 04/12 à 08h00 »
 * si ce n'est pas aujourd'hui. null si absente ou illisible (MED-137).
 */
export function formatRetryAt(retryAt?: string | null, now: Date = new Date()): string | null {
  if (!retryAt) return null
  // Sans désignateur de fuseau, Date lirait l'heure UTC de la passerelle comme une heure locale
  const iso = /(Z|[+-]\d{2}:?\d{2})$/i.test(retryAt) ? retryAt : `${retryAt}Z`
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return null
  const time = `${pad2(at.getHours())}h${pad2(at.getMinutes())}`
  const sameDay = at.getFullYear() === now.getFullYear() && at.getMonth() === now.getMonth() && at.getDate() === now.getDate()
  return sameDay ? time : `le ${pad2(at.getDate())}/${pad2(at.getMonth() + 1)} à ${time}`
}

const retryText = (error?: ErrorDetail | null) => {
  const at = formatRetryAt(error?.retry_at)
  return at ? ` Nouvel essai possible à partir de ${at}.` : ''
}

/** Cause lisible d'un refus ou d'une réponse partielle (codes et raisons de MED-115, MED-131) */
function refusalCause(error?: ErrorDetail | null): string {
  switch (error?.reason) {
    case 'load_curve_budget':
      return "le premier import de l'historique est étalé sur plusieurs heures pour ménager le quota Enedis"
    case 'hourly_limit':
      return 'le quota horaire de la passerelle auprès d\'Enedis est atteint'
    case 'enedis_429':
      return 'Enedis limite le nombre de requêtes'
  }
  switch (error?.code) {
    case 'ENEDIS_RATE_LIMITED':
      return 'Enedis limite le nombre de requêtes'
    case 'ENEDIS_ACCESS_DENIED':
    case 'ACCESS_DENIED':
      return "Enedis refuse l'accès à ce point de livraison"
    case 'RATE_LIMIT_EXCEEDED':
      return 'le quota quotidien de votre compte est atteint'
    case 'PARTIAL_DATA':
      return "une partie de l'historique n'a pas pu être récupérée"
    default:
      return error?.message || 'réponse vide'
  }
}

/** « 1 an et 3 jours » d'après les jours distincts des relevés */
function periodText(readings: MeasureReading[]): string {
  const dayCount = new Set(readings.map((p) => p.date.split(' ')[0].split('T')[0])).size
  const years = Math.floor(dayCount / 365)
  const remainingDays = dayCount % 365
  const yearsText = years > 0 ? `${years} an${years > 1 ? 's' : ''}` : ''
  const daysText = remainingDays > 0 ? `${remainingDays} jour${remainingDays > 1 ? 's' : ''}` : ''
  return [yearsText, daysText].filter(Boolean).join(' et ') || '0 jour'
}

const dedupe = (readings: MeasureReading[]) => {
  const byDate = new Map<string, MeasureReading>()
  readings.forEach((point) => byDate.set(point.date, point))
  return Array.from(byDate.values())
}

export function useUnifiedDataFetch({
  selectedPDL,
  selectedPDLDetails,
  allPDLs,
  pageContext,
}: UseUnifiedDataFetchParams) {
  const queryClient = useQueryClient()
  const { updateConsumptionStatus, updateProductionStatus, resetLoadingStatus } = useDataFetchStore()
  const { broadcast } = useCacheBroadcast()

  const fetchAllData = useCallback(async ({ silent = false }: FetchAllDataOptions = {}) => {
    const notify = silent ? silentToast : toast

    if (!selectedPDL || !selectedPDLDetails) {
      notify.error('Veuillez sélectionner un PDL')
      return
    }

    // Reset all statuses
    resetLoadingStatus()

    // Calculate dates using LOCAL time for user's perspective (France timezone)
    // This ensures that at 0h30 local time, "yesterday" is still the previous calendar day
    const now = new Date()
    const yesterday = new Date(
      now.getFullYear(),
      now.getMonth(),
      now.getDate() - 1,
      12, 0, 0, 0  // Use noon to avoid DST edge cases
    )

    const today = new Date(
      now.getFullYear(),
      now.getMonth(),
      now.getDate(),
      12, 0, 0, 0
    )

    const threeYearsAgo = new Date(
      yesterday.getFullYear(),
      yesterday.getMonth(),
      yesterday.getDate() - 1095,
      12, 0, 0, 0
    )

    const twoYearsAgo = new Date(
      today.getFullYear() - 2,
      today.getMonth(),
      today.getDate(),
      12, 0, 0, 0
    )

    const formatDate = (date: Date) => {
      return date.getFullYear() + '-' +
             String(date.getMonth() + 1).padStart(2, '0') + '-' +
             String(date.getDate()).padStart(2, '0')
    }

    const endDate = formatDate(yesterday)
    const startDate3y = formatDate(threeYearsAgo)
    const startDate2y = formatDate(twoYearsAgo)

    // Un seul statut de synchro par PDL et par chargement (conso et production peuvent partager le PDL)
    const syncStatuses = new Map<string, Promise<LocalSyncStatus | null>>()
    const localStatus = (usagePointId: string) => {
      if (!syncStatuses.has(usagePointId)) syncStatuses.set(usagePointId, loadLocalSyncStatus(usagePointId))
      return syncStatuses.get(usagePointId)!
    }

    logger.log('Starting unified data fetch:', {
      pdl: selectedPDL,
      pageContext,
      hasConsumption: selectedPDLDetails.has_consumption,
      hasProduction: selectedPDLDetails.has_production,
      linkedProductionPdl: selectedPDLDetails.linked_production_pdl_id,
    })

    // Prepare all fetch promises to run in parallel
    const fetchPromises: Promise<void>[] = []

    // Séries incomplètes de ce chargement (partielles, refusées, en erreur) : le bilan final n'annonce
    // le succès de la mise en cache que si cette liste reste vide (MED-137, issue #235)
    const incomplete: string[] = []
    // Séries écrites dans le cache (complètes ou partielles) : sans aucune, rien n'a été « mis en cache »
    let written = 0

    /** Réponse partielle : `success` avec des mesures, mais la passerelle signale qu'il en manque */
    const isPartial = (response?: SeriesResponse | null) => response?.error?.code === 'PARTIAL_DATA'

    /** Mesure à stocker : réponse complète = remplacement, partielle = ajout à la série déjà en cache */
    const measureToStore = (
      key: readonly unknown[],
      data: unknown,
      partial: boolean,
      options: { grandeurMetier: 'CONS' | 'PROD'; unite: string; start: string; end: string },
    ) => {
      if (!partial) return null
      const previous = queryClient.getQueryData<SeriesResponse>(key)?.data
      return mergeMeasures(previous, data, options)
    }

    /** Refus ou réponse vide : signalé, jamais silencieux. Le cache n'est pas touché. */
    const reportRefusal = (label: string, error?: ErrorDetail | null) => {
      incomplete.push(label)
      const text = `${label} : ${refusalCause(error)}.${retryText(error)}`
      // Un refus de quota est temporaire : avertissement ; le reste est une erreur
      if (error?.retry_at || error?.code === 'ENEDIS_RATE_LIMITED' || error?.code === 'RATE_LIMIT_EXCEEDED') {
        notify.warning(text, { duration: 8000 })
      } else {
        notify.error(text, { duration: 8000 })
      }
    }

    /** Série quotidienne (conso, production, puissance max) : la réponse est stockée telle quelle */
    const handleDaily = async (
      response: SeriesResponse | null | undefined,
      key: readonly unknown[],
      label: string,
      setStatus: (status: 'success' | 'error') => void,
      measure: { grandeurMetier: 'CONS' | 'PROD'; unite: string; start: string; end: string },
    ) => {
      if (!response?.success) {
        setStatus('error')
        reportRefusal(label, response?.error)
        return
      }
      // L'invalidation faite avant le chargement relance la requête de la page (même clé) : si elle se
      // termine après notre écriture, sa réponse brute (éventuellement partielle) remplacerait la série
      // fusionnée. On l'annule avant d'écrire (revue MED-137).
      await queryClient.cancelQueries({ queryKey: key })
      if (!isPartial(response)) {
        queryClient.setQueryData(key, response)
        written++
        setStatus('success')
        return
      }
      incomplete.push(label)
      setStatus('error')
      if (response.data) {
        queryClient.setQueryData(key, { ...response, data: measureToStore(key, response.data, true, measure) })
        written++
      }
      notify.warning(
        `${label} : récupération incomplète (reçu : ${periodText(getReadings(response.data))}), ${refusalCause(response.error)}.${retryText(response.error)}`,
        { duration: 8000 },
      )
    }

    /** Courbe détaillée (conso, production) : relevés dédoublonnés, stockés au format 2026 */
    const handleDetail = (
      response: SeriesResponse | null | undefined,
      key: readonly unknown[],
      label: string,
      setStatus: (status: 'success' | 'error') => void,
      measure: { grandeurMetier: 'CONS' | 'PROD'; start: string; end: string },
    ) => {
      if (!response?.success || !response.data) {
        setStatus('error')
        reportRefusal(label, response?.error)
        return
      }
      const partial = isPartial(response)
      const readings = dedupe(getReadings(response.data))
      const options = { ...measure, unite: getUnit(response.data) || 'W' }
      queryClient.setQueryData(key, {
        success: true,
        data:
          measureToStore(key, response.data, partial, options) ??
          buildMeasure(readings, { ...options, pas: getIntervalLength(response.data) }),
      })
      written++
      setStatus(partial ? 'error' : 'success')

      if (partial) {
        incomplete.push(label)
        notify.warning(
          `${label} : récupération incomplète (reçu : ${periodText(readings)}, ${readings.length} points), ${refusalCause(response.error)}. Les jours reçus sont gardés.${retryText(response.error)}`,
          { duration: 10000 },
        )
      } else {
        notify.success(`${label}: ${periodText(readings)}, ${readings.length} points`, { duration: 4000 })
      }
    }

    /** Exception réseau ou HTTP : la série est incomplète */
    const reportException = (label: string, error: unknown, show = true) => {
      incomplete.push(label)
      const err = error as { message?: string; response?: { data?: { error?: { message?: string } } } } | undefined
      if (show) notify.error(`Erreur ${label.toLowerCase()}: ${err?.response?.data?.error?.message || err?.message}`)
    }

    // Determine what data to fetch based on page context
    const shouldFetchConsumption = (pageContext === 'consumption' || pageContext === 'all') && selectedPDLDetails.has_consumption

    // On consumption page, also fetch production if PDL has production capability (direct or linked)
    const hasProductionCapability = selectedPDLDetails.has_production || !!selectedPDLDetails.linked_production_pdl_id
    const shouldFetchProduction = pageContext === 'production' || pageContext === 'all' || (pageContext === 'consumption' && hasProductionCapability)

    logger.log('Data fetch decisions:', { shouldFetchConsumption, shouldFetchProduction, hasProductionCapability })

    // === CONSUMPTION DATA ===
    if (shouldFetchConsumption) {
      const consumptionStatus = await localStatus(selectedPDL)
      const consumptionDailyStart = historyStartDate(startDate3y, oldestLocalDate(consumptionStatus, 'consumption_daily'))
      const maxPowerStart = historyStartDate(startDate3y, oldestLocalDate(consumptionStatus, 'max_power_daily'))
      const consumptionDetailStart = historyStartDate(startDate2y, oldestLocalDate(consumptionStatus, 'consumption_detailed'))

      // Invalidate existing consumption queries
      queryClient.invalidateQueries({ queryKey: ['consumptionDaily', selectedPDL] })
      queryClient.invalidateQueries({ queryKey: ['maxPower', selectedPDL] })

      // Fetch consumption daily data (3 years, or all local history)
      updateConsumptionStatus({ daily: 'loading', dailyRange: { start: consumptionDailyStart, end: endDate } })
      fetchPromises.push(
        (async () => {
          try {
            logger.log(`Fetching consumption daily: ${consumptionDailyStart} → ${endDate}`)
            const dailyData = await enedisApi.getConsumptionDaily(selectedPDL, {
              start: consumptionDailyStart,
              end: endDate,
              use_cache: true,
            })
            await handleDaily(dailyData, ['consumptionDaily', selectedPDL], 'Données quotidiennes de consommation',
              (daily) => updateConsumptionStatus({ daily }),
              { grandeurMetier: 'CONS', unite: 'Wh', start: consumptionDailyStart, end: endDate })
          } catch (error: any) {
            logger.log('Error fetching consumption daily:', error)
            updateConsumptionStatus({ daily: 'error' })
            reportException('Données quotidiennes de consommation', error)
          }
        })()
      )

      // Fetch max power data (3 years, or all local history)
      updateConsumptionStatus({ powerMax: 'loading', powerMaxRange: { start: maxPowerStart, end: endDate } })
      fetchPromises.push(
        (async () => {
          try {
            logger.log(`Fetching max power: ${maxPowerStart} → ${endDate}`)
            const powerData = await enedisApi.getMaxPower(selectedPDL, {
              start: maxPowerStart,
              end: endDate,
              use_cache: true,
            })
            await handleDaily(powerData, ['maxPower', selectedPDL], 'Puissance maximale',
              (powerMax) => updateConsumptionStatus({ powerMax }),
              { grandeurMetier: 'CONS', unite: 'VA', start: maxPowerStart, end: endDate })
          } catch (error: any) {
            logger.log('Error fetching max power:', error)
            updateConsumptionStatus({ powerMax: 'error' })
            // Exception réseau sur la puissance max : pas de toast (donnée annexe), mais le bilan reste incomplet
            reportException('Puissance maximale', error, false)
          }
        })()
      )

      // Fetch consumption detail batch (2 years, or all local history)
      updateConsumptionStatus({ detail: 'loading', detailProgress: { current: 0, total: 1 }, detailRange: { start: consumptionDetailStart, end: endDate } })
      fetchPromises.push(
        (async () => {
          try {
            logger.log(`Fetching consumption detail batch: ${consumptionDetailStart} → ${endDate}`)
            const batchData = await enedisApi.getConsumptionDetailBatch(selectedPDL, {
              start: consumptionDetailStart,
              end: endDate,
              use_cache: true,
            })
            handleDetail(batchData, ['consumptionDetail', selectedPDL], 'Consommation détaillée',
              (detail) => updateConsumptionStatus(
                detail === 'success' ? { detail, detailProgress: { current: 1, total: 1 } } : { detail },
              ),
              { grandeurMetier: 'CONS', start: consumptionDetailStart, end: endDate })
          } catch (error: any) {
            logger.log('Error fetching consumption detail batch:', error)
            updateConsumptionStatus({ detail: 'error' })
            reportException('Données détaillées de consommation', error)
          }
        })()
      )
    }

    // === PRODUCTION DATA ===
    // Only fetch production data when on production page or 'all' context
    // For linked production PDLs, ONLY fetch production data (never consumption)
    if (shouldFetchProduction) {
      // Determine which PDL to use for production data
      let productionPdlUsagePointId: string | null = null

      if (selectedPDLDetails.has_production) {
        // This PDL has production capability
        productionPdlUsagePointId = selectedPDL
      } else if (selectedPDLDetails.linked_production_pdl_id) {
        // This is a consumption PDL linked to a production PDL
        // Find the production PDL in the list to get its usage_point_id
        const productionPDL = allPDLs.find(p => p.id === selectedPDLDetails.linked_production_pdl_id)
        if (productionPDL) {
          productionPdlUsagePointId = productionPDL.usage_point_id
          logger.log(`Using linked production PDL: ${productionPdlUsagePointId} (only production data, not consumption)`)
        }
      }

    if (productionPdlUsagePointId) {
      const productionStatus = await localStatus(productionPdlUsagePointId)
      const productionDailyStart = historyStartDate(startDate3y, oldestLocalDate(productionStatus, 'production_daily'))
      const productionDetailStart = historyStartDate(startDate2y, oldestLocalDate(productionStatus, 'production_detailed'))

      logger.log(`Fetching production data for PDL: ${productionPdlUsagePointId}`)

      // Invalidate existing production queries
      queryClient.invalidateQueries({ queryKey: ['productionDaily', productionPdlUsagePointId] })

      // Fetch production daily data (3 years, or all local history)
      updateProductionStatus({ daily: 'loading', dailyRange: { start: productionDailyStart, end: endDate } })
      fetchPromises.push(
        (async () => {
          try {
            logger.log(`Fetching production daily: ${productionDailyStart} → ${endDate}`)
            const dailyData = await enedisApi.getProductionDaily(productionPdlUsagePointId, {
              start: productionDailyStart,
              end: endDate,
              use_cache: true,
            })
            await handleDaily(dailyData, ['productionDaily', productionPdlUsagePointId], 'Données quotidiennes de production',
              (daily) => updateProductionStatus({ daily }),
              { grandeurMetier: 'PROD', unite: 'Wh', start: productionDailyStart, end: endDate })
          } catch (error: any) {
            logger.log('Error fetching production daily:', error)
            updateProductionStatus({ daily: 'error' })
            reportException('Données quotidiennes de production', error)
          }
        })()
      )

      // Fetch production detail batch (2 years, or all local history)
      updateProductionStatus({ detail: 'loading', detailProgress: { current: 0, total: 1 }, detailRange: { start: productionDetailStart, end: endDate } })
      fetchPromises.push(
        (async () => {
          try {
            logger.log(`Fetching production detail batch: ${productionDetailStart} → ${endDate}`)
            const batchData = await enedisApi.getProductionDetailBatch(productionPdlUsagePointId, {
              start: productionDetailStart,
              end: endDate,
              use_cache: true,
            })
            handleDetail(batchData, ['productionDetail', productionPdlUsagePointId], 'Production détaillée',
              (detail) => updateProductionStatus(
                detail === 'success' ? { detail, detailProgress: { current: 1, total: 1 } } : { detail },
              ),
              { grandeurMetier: 'PROD', start: productionDetailStart, end: endDate })
          } catch (error: any) {
            logger.log('Error fetching production detail batch:', error)
            updateProductionStatus({ detail: 'error' })
            reportException('Données détaillées de production', error)
          }
        })()
      )
    }
    } // End of shouldFetchProduction block

    // Wait for all fetch promises to complete in parallel
    await Promise.all(fetchPromises)

    logger.log('Unified data fetch completed', { incomplete, written })

    // Rien d'écrit et des séries en échec : aucune mise en cache à annoncer
    const nothingWritten = written === 0 && incomplete.length > 0
    if (nothingWritten) {
      notify.warning(`Aucune donnée récupérée (${incomplete.join(', ')}). Réessayez plus tard.`, { duration: 8000 })
    }

    // Show a toast to indicate cache persistence is happening
    const persistToast = nothingWritten ? null : notify.loading('💾 Mise en cache des données...', { duration: 3000 })

    // Laisse au persisteur React Query (IndexedDB, écriture différée) le temps d'écrire avant de prévenir
    // les autres onglets : sans ce délai, ils reliraient un cache périmé
    setTimeout(() => {
      if (persistToast !== null) notify.dismiss(persistToast)
      if (nothingWritten) {
        // Déjà signalé ci-dessus
      } else if (incomplete.length === 0) {
        notify.success('✅ Données mises en cache avec succès !', { duration: 3000 })
      } else {
        // Les données reçues sont bien en cache, mais l'historique n'est pas complet : jamais de « succès »
        notify.info(`💾 Données reçues mises en cache. Historique incomplet : ${incomplete.join(', ')}.`, { duration: 6000 })
      }

      // Broadcast cache update to other tabs (même partiel : les jours reçus ont été écrits)
      logger.log('[UnifiedFetch] Broadcasting CACHE_UPDATED to other tabs')
      broadcast({
        type: 'CACHE_UPDATED',
        timestamp: Date.now(),
        source: 'unified-fetch'
      })
      logger.log('[UnifiedFetch] Broadcast sent')
    }, 1500)
  }, [selectedPDL, selectedPDLDetails, allPDLs, pageContext, queryClient, updateConsumptionStatus, updateProductionStatus, resetLoadingStatus, broadcast])

  return {
    fetchAllData,
  }
}
