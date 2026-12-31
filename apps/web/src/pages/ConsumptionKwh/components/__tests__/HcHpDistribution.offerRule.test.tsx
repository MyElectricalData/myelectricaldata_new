import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { HcHpDistribution } from '../HcHpDistribution'

vi.mock('recharts', () => ({
  PieChart: () => null,
  Pie: () => null,
  Cell: () => null,
  Tooltip: () => null,
}))

const title = 'Répartition HC/HP par année'
const hcHpByYear = [{
  year: '2025',
  periodLabel: '2025',
  startDate: new Date('2025-01-01T00:00:00Z'),
  endDate: new Date('2025-12-31T00:00:00Z'),
  hcKwh: 100, hpKwh: 200, totalKwh: 300,
}]

function renderWith(selectedOffer: Offer, offpeak_hours: unknown, pricing_option = 'HC_HP') {
  const props = { hcHpByYear, selectedOffer, selectedPDLDetails: { pricing_option, offpeak_hours } }
  return render(<HcHpDistribution {...props} />)
}

type Offer = { name: string; offer_type: string; providerName?: string | null }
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

describe('Compteur renseigné pour une partie de l’année', () => {
  const edf = { name: 'Zen Week-End', offer_type: 'HC_WEEKEND', providerName: 'EDF' }
  const nuit = { name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND', providerName: 'Enercoop' }
  const seasons = { winter: ['01:00-05:00'], summer: ['12:00-16:00'] }
  const supposed = /inconnues (.*) : 22h-6h supposées en semaine/

  it.each([
    { label: 'été vide', hours: { ranges: [], seasons: { ...seasons, summer: [] } }, period: "d'avril à octobre" },
    { label: 'hiver vide', hours: { ranges: [], seasons: { ...seasons, winter: [] } }, period: 'de novembre à mars' },
    { label: 'date de début', hours: { ranges: [], seasons: { ...seasons, since: '2025-11-01' } }, period: 'avant le 01/11/2025' },
    {
      label: 'été vide et date de début', hours: { ranges: [], seasons: { winter: ['01:00-05:00'], since: '2025-11-01' } },
      period: "d'avril à octobre et avant le 01/11/2025",
    },
  ])('$label : dit la période où 22h-6h est supposé', ({ hours, period }) => {
    const { container } = renderWith(edf, hours)
    expect(container.textContent?.match(supposed)?.[1]).toBe(period)
  })

  it.each([
    { label: 'plage habituelle en repli', offer: edf, hours: { ranges: ['22:00-06:00'], seasons: { ...seasons, summer: [], since: '2025-11-01' } } },
    { label: 'jour coché', offer: edf, hours: { ranges: [], full_offpeak_weekdays: [2], seasons: { ...seasons, summer: [] } } },
    { label: 'semaine fixée par l’offre', offer: nuit, hours: { ranges: [], seasons: { ...seasons, summer: [] } } },
  ])('$label : rien à supposer', ({ offer, hours }) => {
    expect(renderWith(offer, hours).container).not.toHaveTextContent(/supposées/)
  })
})

describe('Fournisseur de l’offre', () => {
  const unidentified = /Fournisseur de votre offre non identifié/
  const weekendOffer = { name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND' }

  it('introuvable : la mention dit que la règle générale est appliquée', () => {
    expect(renderWith({ ...weekendOffer, providerName: null }, known).container).toHaveTextContent(unidentified)
  })

  it.each([
    { label: 'en cours de chargement', offer: { ...weekendOffer, providerName: undefined } },
    { label: 'connu', offer: { ...weekendOffer, providerName: 'OHM' } },
    { label: 'introuvable, FlexiWatt 2 saisons reconnue par son nom', offer: { name: 'FlexiWatt 2 saisons', offer_type: 'SEASONAL', providerName: null } },
  ])('$label : pas d’avertissement', ({ offer }) => {
    expect(renderWith(offer, known).container).not.toHaveTextContent(unidentified)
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
