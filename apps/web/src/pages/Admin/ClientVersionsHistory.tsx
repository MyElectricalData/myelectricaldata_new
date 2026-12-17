import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { adminApi } from '@/api/admin'
import { OTHERS, toChartSeries, type ClientVersionsHistoryData } from './historyChart'

// MED-249 : historique quotidien des versions d'une famille d'outil (relevé une fois par jour)
const HISTORY_PERIODS = [30, 90, 365]
const COLORS = ['#2563eb', '#16a34a', '#f59e0b', '#dc2626', '#7c3aed', '#0891b2']
const OTHERS_COLOR = '#9ca3af'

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
            <BarChart data={series.rows}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="day" fontSize={12} />
              <YAxis allowDecimals={false} fontSize={12} />
              <Tooltip />
              <Legend />
              {series.keys.map((key, i) => (
                <Bar
                  key={key}
                  dataKey={key}
                  stackId="versions"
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
