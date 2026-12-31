import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MonthlyHcHp } from '../MonthlyHcHp'

vi.mock('recharts', () => ({
  ResponsiveContainer: () => null,
  BarChart: () => null,
  Bar: () => null,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  Tooltip: () => null,
  Legend: () => null,
  ReferenceArea: () => null,
}))

const title = 'Consommation HC/HP par mois'
const monthlyHcHpByYear = [{
  year: '2025',
  startDate: new Date('2025-01-01T00:00:00Z'),
  endDate: new Date('2025-12-31T00:00:00Z'),
  months: Array.from({ length: 12 }, (_, i) => ({
    month: `Mois ${i + 1}`,
    monthKey: `2025-${String(i + 1).padStart(2, '0')}`,
    hcKwh: 100, hpKwh: 200, totalKwh: 300,
  })),
}]

function renderWith(selectedOffer: Offer, offpeak_hours: unknown, pricing_option = 'HC_HP') {
  const props = { monthlyHcHpByYear, selectedOffer, selectedPDLDetails: { pricing_option, offpeak_hours } }
  return render(<MonthlyHcHp {...props} isDarkMode={false} />)
}

type Offer = { name: string; offer_type: string; providerName: string }
const known = { ranges: ['23:00-07:00'] }
const unknownMessage = 'Heures creuses de votre compteur inconnues : 22h-6h supposées en semaine. Vous pouvez les saisir sur la carte de votre compteur, dans le Tableau de bord.'
const weekend = /week\s*[-‑]?\s*ends?\b/i
const holidays = /jours?\s+fériés?/i
const wholeDay = /enti[eè]r|tout\s+le\s+week|toute\s+la\s+journée|toutes?\s+les\s+heures|24\s*h|intégral|en\s+totalité/i
const meterFacts = [wholeDay, /heures?\s+creuses?|\bHC\b/i, /compteur/i, /semaine/i]
const otherNotices = /heures creuses Tempo par défaut|estimation si vous passiez en HC\/HP|Option Flex/i

const rules = [
  {
    offer: { name: 'FlexiWatt 2 saisons', offer_type: 'SEASONAL', providerName: 'Enercoop' },
    meter: false, holidays: true,
    facts: [/\b0\s*h\s*[-–]\s*7\s*h\s+et\s+13\s*h\s*[-–]\s*16\s*h\b/i, /\b11\s*h\s*[-–]\s*17\s*h\b/i],
  },
  {
    offer: { name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND', providerName: 'Enercoop' },
    meter: false, holidays: true,
    facts: [/\b23\s*h\s*[-–]\s*6\s*h\b/i],
  },
  {
    offer: { name: 'Zen Week-End', offer_type: 'HC_WEEKEND', providerName: 'EDF' },
    meter: true, holidays: true, facts: meterFacts,
  },
  {
    offer: { name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND', providerName: 'OHM' },
    meter: true, holidays: false, facts: meterFacts,
  },
]

// Compter les encarts sans compter leurs parents ni le seul nom de l'offre.
function expectRule(container: HTMLElement, rule: typeof rules[number], fallback: boolean) {
  expect(container).toHaveTextContent(title)
  expect(container).not.toHaveTextContent(otherNotices)
  const text = (element: Element) => (element.textContent ?? '').replace(/\s+/g, ' ').replace(unknownMessage, '')
  const hasRule = (element: Element) => {
    const message = text(element)
    return weekend.test(message) && rules.some(({ facts }) => facts.every(fact => fact.test(message)))
  }
  const notices = screen.queryAllByText((_, el) =>
    !!el && hasRule(el) && !Array.from(el.children).some(hasRule),
  )
  expect(notices).toHaveLength(1)
  const message = text(notices[0])
  for (const fact of rule.facts) expect(message).toMatch(fact)
  if (rule.holidays) expect(container).toHaveTextContent(holidays)
  else expect(container).not.toHaveTextContent(holidays)
  if (fallback) expect(container).toHaveTextContent(unknownMessage)
  else expect(container).not.toHaveTextContent(unknownMessage)
}

describe.each(rules)('$offer.providerName, $offer.offer_type', rule => {
  it.each(['HC_HP', 'TEMPO', 'BASE'])('affiche la seule règle sans plage en %s', option => {
    const { container } = renderWith(rule.offer, null, option)
    expectRule(container, rule, rule.meter)
  })

  it('traite les plages vides comme un compteur sans plage', () => {
    const { container } = renderWith(rule.offer, { ranges: [] })
    expectRule(container, rule, rule.meter)
  })

  it.each([
    { label: 'plage connue', hours: known, option: 'HC_HP' },
    { label: 'plage connue en BASE', hours: known, option: 'BASE' },
    { label: 'plages saisonnières seules', hours: { ranges: [], seasons: { winter: ['01:00-07:00'], summer: ['12:00-16:00'] } } },
    { label: 'jour coché seul', hours: { ranges: [], full_offpeak_weekdays: [2] } },
  ])('$label, sans avertissement de plage inconnue', ({ hours, option }) => {
    const { container } = renderWith(rule.offer, hours, option)
    expectRule(container, rule, false)
  })
})

describe('Autres offres', () => {
  const baseWeekend = { name: 'Zen Week-End', offer_type: 'BASE_WEEKEND', providerName: 'EDF' }

  it.each([
    { name: 'Heures creuses', offer_type: 'HC_HP', providerName: 'EDF' },
    baseWeekend,
  ])('masque le bloc sans plage en $offer_type', offer => {
    expect(renderWith(offer, null).container.firstChild).toBeNull()
  })

  it('affiche BASE_WEEKEND avec plages sans règle de week-end', () => {
    const { container } = renderWith(baseWeekend, known)
    expect(container).toHaveTextContent(title)
    expect(container).not.toHaveTextContent(weekend)
    expect(container).not.toHaveTextContent(unknownMessage)
  })

  it.each([
    { name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL', notice: /Option Flex/i },
    { name: 'Tempo', offer_type: 'TEMPO', notice: /heures creuses de l'offre Tempo choisie/i },
  ])('conserve la mention de $name', ({ name, offer_type, notice }) => {
    const { container } = renderWith({ name, offer_type, providerName: 'EDF' }, null)
    expect(container).toHaveTextContent(title)
    expect(container).toHaveTextContent(notice)
    expect(container).not.toHaveTextContent(unknownMessage)
  })
})
