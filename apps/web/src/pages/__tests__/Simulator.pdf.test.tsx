import { expect, it, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import { ejp, nuit, offresCompteur, offresIndependantes, saisonniere, simuler, tempo, zen } from '@/test/simulatorPage'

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

const details = [
  { offre: zen, titres: ['SEMAINE:', 'WEEK-END ET JOURS FÉRIÉS (tout en HC)'] },
  { offre: saisonniere, titres: ['HIVER', 'ÉTÉ'] },
  { offre: ejp, titres: ['HEURES NORMALES', 'HEURES DE POINTE (7h à 1h le lendemain'] },
  { offre: tempo, titres: ['JOURS BLEUS', 'JOURS BLANCS', 'JOURS ROUGES'] },
]
const offres = details.map(({ offre }) => offre)

// Caractères imprimables de Windows-1252 et retours à la ligne.
const horsWinAnsi = /[^\t\r\n\x20-\x7e\xa0-\xff€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–\u2014˜™š›œžŸ]/u

function exporter(bouton: HTMLElement) {
  documents.length = 0
  fireEvent.click(bouton)
  expect(documents).toHaveLength(1)
  return documents[0]
}

function verifierPolice(textes: string[]) {
  const fautifs = textes.filter(texte => horsWinAnsi.test(texte))
  expect(fautifs, `Textes hors WinAnsi\n${fautifs.join('\n')}`).toEqual([])
}

it('le PDF général détaille les quatre offres en WinAnsi', async () => {
  await simuler(nuit, offres)
  const textes = exporter(screen.getByRole('button', { name: 'Exporter en PDF' }))
  expect(textes).toEqual(expect.arrayContaining([
    'Semaine:', 'Week-end et jours fériés:', 'Hiver:', 'Été:',
    'Heures normales:', expect.stringMatching(/^Heures de pointe \(\d+ jours? EJP\):/),
    'Jours Bleus:', 'Jours Blancs:', 'Jours Rouges:',
  ]))
  verifierPolice(textes)
})

it('les PDF individuels conservent les neuf titres et ne contiennent que du WinAnsi', async () => {
  const page = await simuler(nuit, offres)
  const textes = details.flatMap(({ offre, titres }) => {
    const detail = page.deplier(offre)
    const lignes = exporter(detail.getByRole('button', { name: /Exporter en PDF/ }))
    for (const titre of titres) expect(lignes).toContainEqual(expect.stringContaining(titre))
    return lignes
  })
  verifierPolice(textes)
})

const pointe = { ...saisonniere, id: 'pointe', name: 'Saisons et pointe', peak_day_price: 0.5 }

it.each([...offresCompteur, ...offresIndependantes, pointe])('le PDF individuel de $name ne contient que du WinAnsi', async offre => {
  const page = await simuler(nuit, [offre])
  const textes = exporter(page.deplier(offre).getByRole('button', { name: /Exporter en PDF/ }))
  expect(textes.length).toBeGreaterThan(10)
  verifierPolice(textes)
})

it('écrit sans émoji un nom de compteur et une offre qui en portent', async () => {
  const offre = { ...zen, name: 'Zen ⚡ Week-End' }
  const page = await simuler(nuit, [offre], 30, { nom: 'Maison 🏠 d’été' })
  const general = exporter(screen.getByRole('button', { name: 'Exporter en PDF' }))
  expect(general).toContain('Nom: Maison d’été')
  const detail = exporter(page.deplier(offre).getAllByRole('button', { name: /Exporter en PDF/ })[0])
  expect(detail).toContain('EDF - Zen Week-End')
  verifierPolice([...general, ...detail])
})

it('dit sur la page et dans les deux PDF que les offres sont aux prix d’aujourd’hui', async () => {
  const phrase = "Les offres sont calculées aux prix d'aujourd'hui, sur votre consommation passée. " +
    "Si votre offre actuelle n'est plus proposée, elle est calculée avec ses anciens prix. " +
    'Au tarif réglementé, le montant peut différer de la page Consommation (€), qui applique le prix en vigueur chaque jour.'
  const page = await simuler(nuit, [zen])
  expect(screen.getByText(phrase)).toBeInTheDocument()
  // Le PDF coupe la phrase en lignes à la largeur de la page
  const general = exporter(screen.getByRole('button', { name: 'Exporter en PDF' }))
  expect(general.join(' ')).toContain(phrase)
  const detail = exporter(page.deplier(zen).getByRole('button', { name: /Exporter en PDF/ }))
  expect(detail.join(' ')).toContain(phrase)
  verifierPolice([...general, ...detail])
})
