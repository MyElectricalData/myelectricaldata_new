import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import { nuit, simuler, zen } from '@/test/simulatorPage'

const documents = vi.hoisted(() => [] as string[][])

vi.mock('jspdf', async importOriginal => {
  const { jsPDF } = await importOriginal<typeof import('jspdf')>()
  return {
    default: function (...args: ConstructorParameters<typeof jsPDF>) {
      const pdf = new jsPDF(...args)
      const texte = vi.spyOn(pdf, 'text')
      vi.spyOn(pdf, 'save').mockImplementation(() => {
        documents.push(texte.mock.calls.flatMap(([lignes]) => lignes))
        return pdf
      })
      return pdf
    },
  }
})

function tarifDuPdf(bouton: HTMLElement) {
  documents.length = 0
  fireEvent.click(bouton)
  expect(documents).toHaveLength(1)
  return documents[0].find(ligne => ligne.startsWith('Tarif valable depuis'))
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('date le tarif du premier avril sur la page et dans les deux PDF', async () => {
    const offre = { ...zen, valid_from: '2026-03-31T22:00:00+00:00' }
    const page = await simuler(nuit, [offre])
    expect.soft(screen.getByText(/^Tarif du/)).toHaveTextContent('Tarif du 1 avr. 2026')
    const general = tarifDuPdf(screen.getByRole('button', { name: 'Exporter en PDF' }))
    const individuel = tarifDuPdf(page.deplier(offre).getByRole('button', { name: /Exporter en PDF/ }))
    expect.soft(general, 'PDF général').toBe('Tarif valable depuis: 01/04/2026')
    expect.soft(individuel, 'PDF individuel').toBe('Tarif valable depuis: 01/04/2026')
  })
})
