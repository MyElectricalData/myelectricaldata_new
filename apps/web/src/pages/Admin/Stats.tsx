import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { XCircle } from 'lucide-react'
import { adminApi } from '@/api/admin'
import { LoadingOverlay } from '@/components/LoadingOverlay'
import { clientVersionStatus } from './clientVersionStatus'
import ClientVersionsHistory from './ClientVersionsHistory'

// MED-249 : répartition des versions de clients (GET /admin/stats, client_versions)
interface ClientVersionRow {
  version: string
  users: number
  up_to_date: boolean
  ambiguous: boolean
  comparable: boolean
}
interface ClientFamilyRow {
  family: string
  users: number
  versions: ClientVersionRow[]
}
interface ClientVersions {
  latest: string
  days?: number | null
  families: ClientFamilyRow[]
}

// Fenêtres proposées ; '' = tous les clients vus depuis le début de la capture
const PERIODS: Array<{ value: string; label: string }> = [
  { value: '', label: 'Depuis le début' },
  { value: '90', label: '90 derniers jours' },
  { value: '30', label: '30 derniers jours' },
  { value: '7', label: '7 derniers jours' },
]

export default function Stats() {
  const [period, setPeriod] = useState('')
  const days = period ? Number(period) : undefined
  // Sans période, même clé que le tableau de bord (réponse partagée) ; avec, une clé par fenêtre
  const { data: statsResponse, isLoading, isError } = useQuery({
    queryKey: days ? ['admin-stats', { client_days: days }] : ['admin-stats'],
    queryFn: () => adminApi.getGlobalStats(days ? { client_days: days } : undefined),
    refetchInterval: 30000,
  })

  const stats = statsResponse?.success ? (statsResponse.data as { client_versions?: ClientVersions }) : null
  const clientVersions = stats ? stats.client_versions ?? { latest: '-', families: [] } : null

  return (
    <div className="w-full space-y-8">
      {isLoading && <LoadingOverlay dataType="admin" />}

      {isError && !isLoading && (
        <div className="card border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20">
          <div className="flex items-center gap-3">
            <XCircle className="text-red-600 dark:text-red-400" size={24} />
            <div>
              <h3 className="font-semibold text-red-900 dark:text-red-200">Erreur de chargement</h3>
              <p className="text-sm text-red-700 dark:text-red-300">
                Impossible de charger les statistiques. Vérifiez que le backend est accessible.
              </p>
            </div>
          </div>
        </div>
      )}

      {clientVersions && (
        <div>
          <div className="flex flex-wrap items-center justify-between gap-3 mb-1">
            <h2 className="text-2xl font-bold">Versions des clients</h2>
            <label className="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
              Clients vus
              <select
                aria-label="Clients vus"
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
                className="input text-sm py-1 px-2 w-auto"
              >
                {PERIODS.map((p) => (
                  <option key={p.value} value={p.value}>{p.label}</option>
                ))}
              </select>
            </label>
          </div>
          <p className="text-sm text-gray-500 mb-4">
            Dernier User-Agent vu par outil et par utilisateur, de la version la plus récente à la plus ancienne. Repère : version de la passerelle {clientVersions.latest}.
          </p>
          {clientVersions.families.length === 0 ? (
            <div className="card text-sm text-gray-500">Aucun client détecté</div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {clientVersions.families.map((family) => (
                <div key={family.family} className="card">
                  <div className="flex items-center justify-between mb-2">
                    <span className="font-semibold">{family.family}</span>
                    <span className="text-sm text-gray-500">{family.users} utilisateurs</span>
                  </div>
                  <ul className="space-y-1">
                    {family.versions.map((v) => {
                      const { label, dotClass } = clientVersionStatus(v)
                      return (
                        <li key={v.version} className="flex items-center gap-2 text-sm">
                          <span
                            role="img"
                            aria-label={label}
                            title={label}
                            className={`inline-block w-2 h-2 rounded-full ${dotClass}`}
                          />
                          <span className="font-mono">{v.version || 'sans version'}</span>
                          <span title={`${v.users} utilisateurs`} className="ml-auto text-gray-500">{v.users}</span>
                        </li>
                      )
                    })}
                  </ul>
                </div>
              ))}
            </div>
          )}
          <div className="mt-6">
            <ClientVersionsHistory families={clientVersions.families.map((f) => f.family)} />
          </div>
        </div>
      )}
    </div>
  )
}
