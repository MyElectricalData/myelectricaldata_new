import { describe, it, expect } from 'vitest'
import {
  DISCORD_COMMUNITY_URL,
  DISCORD_SUPPORT_URL,
  GITHUB_REPO_URL,
  ISSUE_TYPES,
  MAX_PREFILLED_URL_LENGTH,
  issueLink,
} from '../githubIssue'

// MED-251 : liens d'issue GitHub vers les formulaires de .github/ISSUE_TEMPLATE
// (import.meta.glob : pas de types Node dans ce projet, et la liste est celle des fichiers réellement présents)
const FORMULAIRES = Object.keys(
  import.meta.glob('../../../../../.github/ISSUE_TEMPLATE/*.yml', { query: '?url', import: 'default' })
).map((chemin) => chemin.split('/').pop())

describe('constantes', () => {
  it('vise le dépôt de la passerelle', () => {
    expect(GITHUB_REPO_URL).toBe('https://github.com/MyElectricalData/myelectricaldata_new')
  })

  it('porte les deux liens Discord de la communauté et du support', () => {
    expect(DISCORD_COMMUNITY_URL).toBe('https://discord.com/channels/517999856116039698/1051541847090147449')
    expect(DISCORD_SUPPORT_URL).toBe('https://discord.com/channels/517999856116039698/1575497868943302787')
  })

  it('propose les quatre types d’issue, avec un libellé distinct', () => {
    expect(ISSUE_TYPES.map((t) => t.template)).toEqual([
      'bug_client.yml',
      'bug_passerelle.yml',
      'evolution.yml',
      'question.yml',
    ])
    const labels = ISSUE_TYPES.map((t) => t.label)
    expect(new Set(labels).size).toBe(4)
    // un libellé inclus dans un autre rendrait ambigus les liens retrouvés par leur nom
    for (const a of labels) {
      expect(labels.filter((b) => b.toLowerCase().includes(a.toLowerCase()))).toEqual([a])
    }
    for (const type of ISSUE_TYPES) {
      expect(type.label.trim()).not.toBe('')
      expect(type.description.trim()).not.toBe('')
    }
  })

  it.each(ISSUE_TYPES.map((t) => [t.template]))('le formulaire %s existe dans .github/ISSUE_TEMPLATE', (template) => {
    expect(FORMULAIRES).toContain(template)
  })
})

describe('issueLink', () => {
  it('sans rapport : lien direct vers le formulaire', () => {
    expect(issueLink('bug_client.yml')).toEqual({
      url: `${GITHUB_REPO_URL}/issues/new?template=bug_client.yml`,
      prefilled: false,
    })
  })

  it.each([undefined, '', '   \n'])('rapport vide (%j) : pas de préremplissage', (rapport) => {
    const { url, prefilled } = issueLink('bug_client.yml', rapport)
    expect(prefilled).toBe(false)
    expect(url).not.toContain('debug_report')
  })

  it('rapport court : champ debug_report prérempli, restituable à l’identique', () => {
    const rapport = '## Versions\n- app: 2.11.0 & co\n#tag 100% « accentué »\n\n```\nligne\n```'
    const { url, prefilled } = issueLink('bug_client.yml', rapport)

    expect(prefilled).toBe(true)
    const parsed = new URL(url)
    expect(parsed.origin + parsed.pathname).toBe(`${GITHUB_REPO_URL}/issues/new`)
    expect(parsed.searchParams.get('template')).toBe('bug_client.yml')
    expect(parsed.searchParams.get('debug_report')).toBe(rapport)
    expect(url).not.toMatch(/\s/) // aucune espace ni retour à la ligne brut dans l'URL
  })

  it('rapport trop long : lien sans préremplissage (GitHub refuse les URL trop longues)', () => {
    const { url, prefilled } = issueLink('bug_client.yml', 'x'.repeat(20_000))
    expect(prefilled).toBe(false)
    expect(url).toBe(`${GITHUB_REPO_URL}/issues/new?template=bug_client.yml`)
  })

  it('le seuil tient compte de l’encodage (un accent coûte plusieurs caractères)', () => {
    const { url, prefilled } = issueLink('bug_client.yml', 'é\n'.repeat(2000))
    if (prefilled) expect(url.length).toBeLessThanOrEqual(MAX_PREFILLED_URL_LENGTH)
    expect(url.length).toBeLessThanOrEqual(MAX_PREFILLED_URL_LENGTH)
  })

  it('une URL préremplie ne dépasse jamais le seuil, qui reste sous la limite de GitHub', () => {
    expect(MAX_PREFILLED_URL_LENGTH).toBeLessThanOrEqual(8000)
    expect(MAX_PREFILLED_URL_LENGTH).toBeGreaterThanOrEqual(2000)
    for (const taille of [10, 500, 1500, 3000, 6000]) {
      const { url } = issueLink('bug_client.yml', 'a'.repeat(taille))
      expect(url.length).toBeLessThanOrEqual(MAX_PREFILLED_URL_LENGTH)
    }
  })

  it('les formulaires sans rapport (évolution, question) ne sont jamais préremplis', () => {
    expect(issueLink('question.yml', 'rapport court').prefilled).toBe(false)
    expect(issueLink('evolution.yml', 'rapport court').url).toBe(`${GITHUB_REPO_URL}/issues/new?template=evolution.yml`)
  })

  it('refuse un formulaire inconnu', () => {
    expect(() => issueLink('nimporte-quoi.yml')).toThrow()
  })
})
