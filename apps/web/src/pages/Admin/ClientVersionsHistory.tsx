import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { adminApi } from '@/api/admin'
import { OTHERS, toChartSeries, type ClientVersionsHistoryData } from './historyChart'

// MED-249 : historique quotidien des versions d'une famille d'outil (relevé une fois par jour)
const HISTORY_PERIODS = [30, 90, 365]
// Dégradé de teintes voisines, même clarté : de la version la plus récente (vert) à la plus ancienne (rose)
const COLORS = ['#34d399', '#22d3ee', '#60a5fa', '#818cf8', '#c084fc', '#f472b6']
const OTHERS_COLOR = '#94a3b8'

export default function ClientVersionsHistory({ families }: { families: string[] }) {
  const [picked, setPicked] = useState('')
  const [days, setDays] = useState(30)
  // famille choisie, sinon la première (la plus utilisée) ; une famille disparue de la fenêtre retombe dessus
  const family = families.includes(picked) ? picked : families[0] ?? ''

  const { data: response, isLoading, isError } = useQuery({
    queryKey: ['admin-client-versions-history', family, days],
    queryFn: () => adminApi.getClientVersionsHistory(family, days),
    enabled: family !== '',
    retry: false,
  })

  const history = response?.success ? (response.data as ClientVersionsHistoryData) : null
  const series = history ? toChartSeries(history) : null

  if (families.length === 0) return null

  return (
    <div className="card">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-1">
        <h3 className="text-lg font-semibold">Historique des versions</h3>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <select
            aria-label="Famille d'outil"
            value={family}
            onChange={(e) => setPicked(e.target.value)}
            className="input text-sm py-1 px-2 w-auto"
          >
            {families.map((f) => (
              <option key={f} value={f}>{f}</option>
            ))}
          </select>
          <select
            aria-label="Période de l'historique"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="input text-sm py-1 px-2 w-auto"
          >
            {HISTORY_PERIODS.map((d) => (
              <option key={d} value={d}>{d} jours</option>
            ))}
          </select>
        </div>
      </div>
      <p className="text-sm text-gray-500 mb-4">
        Comptes vus chaque jour, par version (relevé quotidien, jour UTC). Au-delà de 6 versions, le reste est regroupé dans « {OTHERS} ».
      </p>
      {isLoading ? (
        <div className="text-sm text-gray-500">Chargement de l'historique…</div>
      ) : isError ? (
        <div className="text-sm text-gray-500">Historique indisponible.</div>
      ) : !series || series.rows.length === 0 ? (
        <div className="text-sm text-gray-500">Pas encore d'historique : le premier relevé a lieu dans la journée.</div>
      ) : (
        <div className="h-72">
          <ResponsiveContainer width="100%" height="100%">
            {/* key : recharts empile dans l'ordre de montage des séries ; sans remontage, une version
                apparue après un changement de famille ou de période se retrouverait en haut de la pile */}
            <BarChart key={series.keys.join('|')} data={series.rows}>
              <CartesianGrid strokeDasharray="3 3" stroke="#9CA3AF" opacity={0.25} vertical={false} />
              <XAxis dataKey="day" fontSize={12} stroke="#9CA3AF" tickLine={false} />
              <YAxis allowDecimals={false} fontSize={12} stroke="#9CA3AF" tickLine={false} axisLine={false} />
              <Tooltip
                cursor={{ fill: 'rgba(59, 130, 246, 0.1)' }}
                contentStyle={{
                  backgroundColor: '#1F2937',
                  border: '1px solid #374151',
                  borderRadius: '8px',
                  color: '#F9FAFB',
                }}
                itemStyle={{ padding: 0, fontSize: 13 }}
                wrapperStyle={{ zIndex: 10 }}
                itemSorter={(item) => series.keys.indexOf(String(item.dataKey))}
              />
              <Legend
                itemSorter={null}
                iconType="circle"
                iconSize={10}
                formatter={(value) => <span className="text-sm text-gray-600 dark:text-gray-300">{value}</span>}
              />
              {series.keys.map((key, i) => (
                <Bar
                  key={key}
                  dataKey={key}
                  stackId="versions"
                  maxBarSize={48}
                  fill={key === OTHERS ? OTHERS_COLOR : COLORS[i % COLORS.length]}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  )
}
