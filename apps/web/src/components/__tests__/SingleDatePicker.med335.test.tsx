import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { SingleDatePicker } from '../SingleDatePicker'

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-08-31T22:30:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it('affiche le premier août sans décalage', () => {
    render(<SingleDatePicker value="2026-08-01" onChange={vi.fn()} />)
    expect(screen.getByRole('button')).toHaveTextContent('samedi 1 août 2026')
  })

  it('marque le jour courant de Paris et ouvre sur son mois', () => {
    render(<SingleDatePicker value="" onChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('button'))
    expect(document.querySelector('[data-today]')).toHaveAttribute('data-day', '2026-09-01')
  })

  it('renvoie le jour choisi dans le calendrier', () => {
    const onChange = vi.fn()
    render(<SingleDatePicker value="2026-08-15" onChange={onChange} />)
    fireEvent.click(screen.getByRole('button'))
    fireEvent.click(within(screen.getByRole('grid')).getByText('1'))
    expect(onChange).toHaveBeenCalledWith('2026-08-01')
  })
})
