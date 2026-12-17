// MED-249 : mise en forme de l'historique quotidien des versions (GET /admin/client-versions/history)

export interface ClientVersionsHistoryPoint {
  day: string
  versions: Record<string, number>
}

export interface ClientVersionsHistoryData {
  family: string
  days: number
  versions: string[]
  points: ClientVersionsHistoryPoint[]
}

export const OTHERS = 'Autres'

export interface ChartSeries {
  keys: string[]
  rows: Array<Record<string, string | number>>
}

// Garde les `top` versions les plus vues sur la période (somme des jours), le reste est fusionné en
// « Autres ». Les séries suivent l'ordre de l'API (version la plus récente d'abord), « Autres » en dernier.
export function toChartSeries(data: ClientVersionsHistoryData, top = 6): ChartSeries {
  const totals = new Map<string, number>()
  for (const point of data.points) {
    for (const [version, users] of Object.entries(point.versions)) {
      totals.set(version, (totals.get(version) ?? 0) + users)
    }
  }
  const ranked = [...data.versions].sort((a, b) => (totals.get(b) ?? 0) - (totals.get(a) ?? 0))
  const kept = new Set(ranked.slice(0, top))
  const keys = data.versions.filter((v) => kept.has(v))
  const hasOthers = data.versions.length > keys.length
  const rows = data.points.map((point) => {
    const row: Record<string, string | number> = { day: point.day }
    for (const key of keys) row[key] = point.versions[key] ?? 0
    if (hasOthers) {
      row[OTHERS] = Object.entries(point.versions)
        .filter(([version]) => !kept.has(version))
        .reduce((sum, [, users]) => sum + users, 0)
    }
    return row
  })
  return { keys: hasOthers ? [...keys, OTHERS] : keys, rows }
}
