import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { pdlApi } from '@/api/pdl'
import PDLCard from '@/components/PDLCard'
import type { PDL } from '@/types/api'

type Patch = Parameters<typeof pdlApi.updateContract>[1]
type Hours = Record<string, unknown>

/** Le client garde aussi les plages absentes de l'envoi (with_ranges à l'API) ; le serveur les efface */
function mergeHours(current: Hours, incoming: NonNullable<Patch['offpeak_hours']>, isClientMode: boolean): Hours {
  const next: Hours = Array.isArray(incoming) ? { ranges: incoming } : { ...incoming }
  for (const key of ['full_offpeak_weekdays', 'seasons', ...(isClientMode ? ['ranges'] : [])]) {
    if (!(key in next) && key in current) next[key] = current[key]
  }
  if (next.seasons == null || Object.keys(next.seasons).length === 0) delete next.seasons
  return next
}

export class ContractServer {
  power = 9
  hours: Hours = { ranges: ['22:00-06:00', '13:00-15:00'] }
  pending: { accept: () => void; refuse: (error: Error) => void }[] = []
  maxConcurrent = 0
  isClientMode = false

  constructor(private readonly fields: Pick<PDL, 'selected_offer_id' | 'shared_owner_email'> = {}) {}

  snapshot = (): PDL => ({
    ...this.fields,
    id: 'pdl-test',
    usage_point_id: '00000000000001',
    created_at: '2025-01-01',
    has_consumption: true,
    subscribed_power: this.power,
    // Le type web historique ne décrit pas encore le format canonique de l'API.
    offpeak_hours: structuredClone(this.hours) as PDL['offpeak_hours'],
  })

  update: typeof pdlApi.updateContract = (id, patch) => new Promise((resolve, reject) => {
    if (id !== 'pdl-test') throw new Error('PDL inconnu')
    const data = structuredClone(patch)
    const finish = () => this.pending.splice(this.pending.indexOf(request), 1)
    const request = {
      accept: () => {
        finish()
        if (data.subscribed_power !== undefined) this.power = data.subscribed_power
        if (data.offpeak_hours) this.hours = mergeHours(this.hours, data.offpeak_hours, this.isClientMode)
        resolve({ success: true, timestamp: '', data: this.snapshot() })
      },
      refuse: (error: Error) => {
        finish()
        reject(error)
      },
    }
    this.pending.push(request)
    this.maxConcurrent = Math.max(this.maxConcurrent, this.pending.length)
  })
}

export function renderCard(server: ContractServer, isClientMode: boolean) {
  server.isClientMode = isClientMode
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function Dashboard() {
    const { data } = useQuery({ queryKey: ['pdls'], queryFn: async () => [server.snapshot()] })
    return data && <PDLCard pdl={data[0]} allPdls={data} isClientMode={isClientMode}
      onViewDetails={() => {}} onDelete={() => {}} />
  }
  render(<QueryClientProvider client={client}><Dashboard /></QueryClientProvider>)
}
