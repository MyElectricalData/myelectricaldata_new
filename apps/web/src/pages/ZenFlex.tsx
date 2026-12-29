import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Clock, Info } from 'lucide-react'
import { zenFlexApi, zenFlexDaysQueryOptions, type ZenFlexDay, type ZenFlexDayType } from '../api/zen-flex'
import { syncApi } from '../api/sync'
import { useAppMode } from '../hooks/useAppMode'
import { toast } from '../stores/notificationStore'
import { buildZenFlexCalendar, countZenFlexDaysByYear, zenFlexDateKey, zenFlexYearBalance, zenFlexYearKey, type ZenFlexDayBalance } from '../utils/zenFlex'

// Calendrier EDF Zen Week-End Option Flex (MED-33) : jours Éco, Sobriété et Bonus publiés par EDF,
// servis par /zen-flex/days (mode serveur) ou synchronisés depuis la passerelle (mode client)

const DAY_INFO: Record<ZenFlexDayType | 'UNKNOWN', { label: string; cell: string; card: string; description: string }> = {
  ECO: {
    label: 'Jour Éco',
    cell: 'bg-green-500 text-white',
    card: 'bg-green-500 text-white border-green-600',
    description: 'Tarif Éco',
  },
  SOBRIETE: {
    label: 'Jour Sobriété',
    cell: 'bg-red-500 text-white',
    card: 'bg-red-500 text-white border-red-600',
    description: 'Tarif majoré : réduisez votre consommation, surtout de 8h à 13h et de 18h à 20h',
  },
  BONUS: {
    label: 'Jour Bonus',
    cell: 'bg-sky-400 text-white',
    card: 'bg-sky-400 text-white border-sky-500',
    description: 'Tarif Éco, avec un avantage proposé par EDF',
  },
  UNKNOWN: {
    label: 'Non publié',
    cell: 'bg-gray-100 dark:bg-gray-700 text-gray-400',
    card: 'bg-gray-300 dark:bg-gray-600 text-gray-700 dark:text-gray-300 border-gray-400',
    description: 'Type du jour pas encore publié par EDF',
  },
}

const MONTH_NAMES = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']

const formatDay = (isoDate: string) => {
  const [year, month, day] = isoDate.split('-').map(Number)
  return new Date(year, month - 1, day).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
}

const plural = (count: number, label: string) => `${count} ${count > 1 ? 'jours' : 'jour'} ${label}`

const formatLastSync = (isoString: string | null | undefined) => {
  if (!isoString) return 'Jamais'
  const diffMins = Math.floor((Date.now() - new Date(isoString).getTime()) / 60000)
  if (diffMins < 1) return 'À l\'instant'
  if (diffMins < 60) return `Il y a ${diffMins} min`
  if (diffMins < 24 * 60) return `Il y a ${Math.floor(diffMins / 60)}h`
  return new Date(isoString).toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function DayCard({ title, day }: { title: string; day: { date: string; day_type: ZenFlexDayType | null } | undefined }) {
  const info = DAY_INFO[day?.day_type ?? 'UNKNOWN']
  return (
    <div className={`rounded-xl p-6 border-2 shadow-sm ${info.card}`}>
      <p className="text-sm font-medium opacity-90">{title}</p>
      {day?.date && <p className="text-xs opacity-80 capitalize">{formatDay(day.date)}</p>}
      <p className="text-2xl font-bold mt-2">{info.label}</p>
      <p className="text-sm mt-1 opacity-90">{info.description}</p>
    </div>
  )
}

function RemainingCard({ title, balance, border, text, bar, note }: { title: string; balance: ZenFlexDayBalance; border: string; text: string; bar: string; note: string }) {
  return (
    <div className={`bg-white dark:bg-gray-800 rounded-lg p-4 border-l-4 shadow ${border}`}>
      <div className="flex items-center justify-between mb-2">
        <span className="text-sm font-semibold text-gray-600 dark:text-gray-400">{title}</span>
        <span className={`text-2xl font-bold ${text}`}>{balance.remaining ?? '?'}</span>
      </div>
      <div className="flex items-center justify-between text-sm text-gray-500 dark:text-gray-400">
        <span>Utilisés ou annoncés : {balance.used}</span>
        <span>/ {balance.quota}</span>
      </div>
      <div className="mt-2 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
        <div className={`h-full transition-all ${bar}`} style={{ width: `${Math.min((balance.used / balance.quota) * 100, 100)}%` }} />
      </div>
      <p className="text-xs text-gray-500 dark:text-gray-400 mt-2">{note}</p>
    </div>
  )
}

export default function ZenFlex() {
  const { isClientMode } = useAppMode()
  const queryClient = useQueryClient()
  const [syncing, setSyncing] = useState(false)

  const { data: daysResponse, isLoading } = useQuery({ ...zenFlexDaysQueryOptions(), refetchInterval: 60 * 60 * 1000 })
  const { data: todayResponse } = useQuery({
    queryKey: ['zen-flex-today'],
    queryFn: () => zenFlexApi.getToday(),
    staleTime: 5 * 60 * 1000,
    refetchInterval: 15 * 60 * 1000,
  })
  const { data: syncStatus } = useQuery({
    queryKey: ['zen-flex-sync-status'],
    queryFn: () => syncApi.getZenFlexStatus(),
    enabled: isClientMode,
    refetchInterval: 60000,
  })

  const handleSync = async () => {
    setSyncing(true)
    const loadingId = toast.loading('Synchronisation du calendrier Zen Flex...')
    try {
      const response = await syncApi.syncZenFlexNow()
      toast.dismiss(loadingId)
      const result = response.data
      if (result?.errors && result.errors.length > 0) {
        toast.warning(`Synchronisation partielle : ${result.created} créés, ${result.updated} mis à jour, ${result.errors.length} erreur(s)`)
      } else if (response.success && result) {
        if (result.created > 0 || result.updated > 0) {
          toast.success(`Synchronisation réussie : ${result.created} créés, ${result.updated} mis à jour`)
        } else {
          toast.info('Aucune nouvelle donnée Zen Flex à synchroniser')
        }
      } else {
        toast.error('Échec de la synchronisation')
      }
      queryClient.invalidateQueries({ queryKey: ['zen-flex-days'] })
      queryClient.invalidateQueries({ queryKey: ['zen-flex-today'] })
      queryClient.invalidateQueries({ queryKey: ['zen-flex-sync-status'] })
    } catch (err) {
      toast.dismiss(loadingId)
      toast.error(`Échec de la synchronisation : ${err instanceof Error ? err.message : 'Erreur inconnue'}`)
    } finally {
      setSyncing(false)
    }
  }

  if (isLoading) {
    return (
      <div className="w-full flex items-center justify-center py-12">
        <p className="text-gray-600 dark:text-gray-400">Chargement des données...</p>
      </div>
    )
  }

  const loadedDays: ZenFlexDay[] = daysResponse?.success && Array.isArray(daysResponse.data) ? daysResponse.data : []
  // Aujourd'hui et demain sont relus plus souvent que le calendrier (gardé 1 h) : un jour tout juste annoncé
  // le complète, sinon la carte « Demain » le montrerait sans qu'il soit déduit des jours restants
  const loadedDates = new Set(loadedDays.map(day => day.date))
  const announcedDays = [todayResponse?.data?.today, todayResponse?.data?.tomorrow]
    .filter((day): day is ZenFlexDay => !!day?.day_type && !loadedDates.has(day.date))
  const allDays = loadedDays.length > 0 ? [...loadedDays, ...announcedDays] : loadedDays
  const dayTypes = buildZenFlexCalendar(allDays)
  const yearCounts = countZenFlexDaysByYear(allDays)
  const today = todayResponse?.data?.today?.date ?? zenFlexDateKey(new Date())
  const balance = zenFlexYearBalance(dayTypes, today)

  // Jours groupés par année civile puis par mois (clé YYYY-MM)
  const monthsByYear = new Map<string, Set<string>>()
  for (const day of allDays) {
    const year = zenFlexYearKey(day.date)
    const months = monthsByYear.get(year) ?? new Set<string>()
    months.add(day.date.slice(0, 7))
    monthsByYear.set(year, months)
  }
  const years = Array.from(monthsByYear.keys()).sort().reverse()

  const syncButton = isClientMode && (
    <div className="flex items-center gap-3">
      <span className="flex items-center gap-1 text-sm text-gray-600 dark:text-gray-400">
        <Clock className="w-4 h-4" />
        Dernière synchro : {formatLastSync(syncStatus?.data?.last_sync_at)}
      </span>
      <button
        onClick={handleSync}
        disabled={syncing}
        className="flex items-center gap-2 px-4 py-2 bg-primary-600 hover:bg-primary-700 dark:bg-primary-500 dark:hover:bg-primary-600 text-white rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
      >
        <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
        {syncing ? 'Synchronisation...' : 'Synchroniser'}
      </button>
    </div>
  )

  const renderMonth = (monthKey: string) => {
    const [year, month] = monthKey.split('-').map(Number)
    const firstDayOfWeek = new Date(year, month - 1, 1).getDay()
    const offset = firstDayOfWeek === 0 ? 6 : firstDayOfWeek - 1 // lundi = 0
    const daysInMonth = new Date(year, month, 0).getDate()

    return (
      <div key={monthKey} className="bg-white dark:bg-gray-800 rounded-lg p-4 shadow">
        <h3 className="font-semibold text-lg mb-3 text-center">{MONTH_NAMES[month - 1]} {year}</h3>
        <div className="grid grid-cols-7 gap-1 mb-2">
          {['L', 'M', 'M', 'J', 'V', 'S', 'D'].map((label, idx) => (
            <div key={idx} className="text-center text-xs font-semibold text-gray-600 dark:text-gray-400">{label}</div>
          ))}
        </div>
        <div className="grid grid-cols-7 gap-1">
          {Array.from({ length: offset }, (_, idx) => <div key={`offset-${idx}`} />)}
          {Array.from({ length: daysInMonth }, (_, idx) => {
            const dayNum = idx + 1
            const date = `${monthKey}-${String(dayNum).padStart(2, '0')}`
            const type = dayTypes.get(date)
            const info = DAY_INFO[type ?? 'UNKNOWN']
            return (
              <div
                key={date}
                className={`aspect-square flex items-center justify-center text-sm font-medium rounded ${info.cell}`}
                title={`${dayNum} - ${info.label}`}
              >
                {dayNum}
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  return (
    <div className="w-full space-y-8">
      {syncButton && <div className="flex justify-end">{syncButton}</div>}

      {/* Aujourd'hui et demain */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <DayCard title="Aujourd'hui" day={todayResponse?.data?.today} />
        <DayCard title="Demain" day={todayResponse?.data?.tomorrow} />
      </div>

      {/* Jours restants de l'année civile */}
      {years.length > 0 && (
        <div>
          <h2 className="text-lg font-semibold">Jours restants en {today.slice(0, 4)}</h2>
          <p className="text-sm text-gray-600 dark:text-gray-400 mt-1 mb-4">Du 1er janvier au 31 décembre</p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <RemainingCard
              title="Jours Sobriété restants"
              balance={balance.sobriete}
              border="border-red-500"
              text="text-red-600 dark:text-red-400"
              bar="bg-red-500"
              note="Au maximum : EDF peut en utiliser moins."
            />
            <RemainingCard
              title="Jours Éco restants"
              balance={balance.eco}
              border="border-green-500"
              text="text-green-600 dark:text-green-400"
              bar="bg-green-500"
              note="Au minimum, jours Bonus compris."
            />
          </div>
          {balance.sobriete.remaining === null && (
            <p className="text-sm text-yellow-700 dark:text-yellow-300 mt-2">
              Calendrier {today.slice(0, 4)} incomplet : les jours restants s'afficheront quand tous les jours passés seront connus.
            </p>
          )}
        </div>
      )}

      <div className="p-4 bg-blue-50 dark:bg-blue-900/20 border border-blue-200 dark:border-blue-800 rounded-lg flex gap-3">
        <Info className="w-5 h-5 flex-shrink-0 text-blue-600 dark:text-blue-400" />
        <p className="text-sm text-blue-800 dark:text-blue-200">
          <strong>Zen Week-End Option Flex (EDF)</strong> : chaque jour est Éco, Sobriété ou Bonus selon le calendrier publié par EDF
          la veille. Les jours Sobriété sont facturés au tarif majoré, les jours Éco et Bonus au tarif Éco. EDF fixe au maximum 20 jours
          Sobriété par année civile, 5 de suite au plus, entre le 1er janvier et le 15 avril ou entre le 15 octobre et le 31 décembre, jamais le
          week-end ni un jour férié.
          Heures creuses tous les jours de 13h à 18h et de 20h à 8h.
        </p>
      </div>

      {/* Légende */}
      <div className="flex gap-6 flex-wrap">
        {(['ECO', 'SOBRIETE', 'BONUS', 'UNKNOWN'] as const).map(type => (
          <div key={type} className="flex items-center gap-2">
            <div className={`w-6 h-6 rounded ${DAY_INFO[type].cell}`}></div>
            <span className="text-sm">{DAY_INFO[type].label}</span>
          </div>
        ))}
      </div>

      {years.length === 0 ? (
        <div className="p-4 bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-200 dark:border-yellow-800 rounded-lg">
          <p className="text-sm text-yellow-800 dark:text-yellow-200">
            Aucune donnée Zen Flex disponible.
            {isClientMode && ' Cliquez sur « Synchroniser » pour récupérer le calendrier depuis la passerelle.'}
          </p>
        </div>
      ) : (
        <div className="space-y-12">
          {years.map(year => {
            const counts = yearCounts.get(year) ?? { ECO: 0, SOBRIETE: 0, BONUS: 0 }
            const months = Array.from(monthsByYear.get(year) ?? []).sort().reverse()
            return (
              <div key={year}>
                <div className="mb-4">
                  <h2 className="text-lg font-semibold">Calendrier Zen Flex {year}</h2>
                  <div className="flex gap-4 mt-2 text-sm">
                    <span className="text-green-600 dark:text-green-400">{plural(counts.ECO, 'Éco')}</span>
                    <span className="text-red-600 dark:text-red-400">{plural(counts.SOBRIETE, 'Sobriété')}</span>
                    <span className="text-sky-600 dark:text-sky-400">{plural(counts.BONUS, 'Bonus')}</span>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                  {months.map(renderMonth)}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
