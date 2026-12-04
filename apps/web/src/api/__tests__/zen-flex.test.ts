import { beforeEach, describe, expect, it, vi } from 'vitest'
import { apiClient } from '@/api/client'
import { zenFlexApi } from '@/api/zen-flex'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

beforeEach(() => vi.clearAllMocks())

describe('client Zen Flex', () => {
  it('transmet les bornes présentes et retourne la réponse', async () => {
    const response = { success: true, data: [{ date: '2026-12-01', day_type: 'ECO', updated_at: '2026-12-01T00:00:00Z' }], timestamp: '2026-12-04T20:00:00Z' }
    vi.mocked(apiClient.get).mockResolvedValue(response)
    await expect(zenFlexApi.getDays('2026-12-01', '2026-12-04')).resolves.toEqual(response)
    expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', { start: '2026-12-01', end: '2026-12-04' })
  })
  it('omet les bornes absentes', async () => {
    await zenFlexApi.getDays()
    await zenFlexApi.getDays('2026-12-01')
    await zenFlexApi.getDays(undefined, '2026-12-04')
    expect(apiClient.get).toHaveBeenNthCalledWith(1, 'zen-flex/days', {})
    expect(apiClient.get).toHaveBeenNthCalledWith(2, 'zen-flex/days', { start: '2026-12-01' })
    expect(apiClient.get).toHaveBeenNthCalledWith(3, 'zen-flex/days', { end: '2026-12-04' })
  })
  it('demande le jour courant', async () => {
    await zenFlexApi.getToday()
    expect(apiClient.get).toHaveBeenCalledWith('zen-flex/today')
  })
})
