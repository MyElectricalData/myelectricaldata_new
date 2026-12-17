import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { CoverageWarning } from '../CoverageWarning'
import { computeSimulatorCoverage } from '@/utils/simulatorCoverage'

const range = (from: string, to: string): string[] => {
  const days: string[] = []
  for (let t = Date.parse(from + 'T00:00:00Z'); t <= Date.parse(to + 'T00:00:00Z'); t += 86400000) {
    days.push(new Date(t).toISOString().slice(0, 10))
  }
  return days
}

const renderWarning = (props: Parameters<typeof CoverageWarning>[0]) =>
  render(
    <MemoryRouter>
      <CoverageWarning {...props} />
    </MemoryRouter>,
  )

describe('Bandeau de couverture partielle du simulateur', () => {
  it('affiche la plage couverte et le lien Consommation pour l’année glissante de l’issue #279', () => {
    const coverage = computeSimulatorCoverage('2025-12-17', '2026-12-16', range('2026-08-01', '2026-12-16'), { today: '2026-12-17' })
    renderWarning({ coverage })
    const alert = screen.getByRole('alert')
    expect(alert.textContent).toContain('Seuls 138 jours sur 365 ont des données')
    expect(alert.textContent).toContain('du 1 août 2026 au 16 décembre 2026')
    expect(screen.getByRole('link', { name: 'Consommation' }).getAttribute('href')).toBe('/consumption_kwh')
  })

  it('ne rend rien pour une année complète', () => {
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', range('2025-01-01', '2025-12-31'), { today: '2026-12-17' })
    const { container } = renderWarning({ coverage })
    expect(container.textContent).toBe('')
  })

  it('ne rend rien sans simulation', () => {
    const { container } = renderWarning({ coverage: null })
    expect(container.textContent).toBe('')
  })

  it('retire le lien quand aucun jour manquant n’est récupérable chez Enedis', () => {
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', range('2025-06-01', '2025-12-31'), {
      oldestAvailableDate: '2025-06-01',
      today: '2026-12-17',
    })
    renderWarning({ coverage, oldestAvailableDate: '2025-06-01' })
    expect(screen.getByRole('alert').textContent).toContain('Enedis ne fournit pas de données avant le 1 juin 2025')
    expect(screen.queryByRole('link')).toBeNull()
  })
})
