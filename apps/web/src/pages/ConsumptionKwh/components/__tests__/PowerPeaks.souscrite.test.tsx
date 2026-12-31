import { cloneElement, type ReactElement } from 'react'
import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { PowerPeaks } from '../PowerPeaks'

// jsdom ne mesure pas le conteneur. On conserve les axes et la ligne de référence de Recharts.
vi.mock('recharts', async importOriginal => ({
  ...await importOriginal<typeof import('recharts')>(),
  ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number, height: number }> }) =>
    cloneElement(children, { width: 800, height: 350 }),
}))

it('trace la puissance souscrite de 36 kVA même si les pics avoisinent 3 kVA', () => {
  const { container } = render(
    <PowerPeaks
      selectedPDLDetails={{ subscribed_power: 36 }}
      isDarkMode={false}
      powerByYearData={[{
        label: '2025',
        startDate: new Date('2025-12-01'),
        endDate: new Date('2025-12-02'),
        data: [
          { date: '2025-12-01', power: 2.9, time: '18:30', year: '2025' },
          { date: '2025-12-02', power: 3.1, time: '19:00', year: '2025' },
        ],
      }]}
    />,
  )

  // La note sous le graphique mentionne aussi la puissance souscrite.
  const graphique = container.querySelector('.recharts-wrapper > svg')
  expect(graphique).toHaveTextContent('Puissance souscrite: 36 kVA')
})
