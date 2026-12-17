// Liens d'issue GitHub (MED-251) : un lien par formulaire de .github/ISSUE_TEMPLATE,
// avec le rapport de debug prérempli quand l'URL reste assez courte pour GitHub.

export const GITHUB_REPO_URL = 'https://github.com/MyElectricalData/myelectricaldata_new'
export const DISCORD_COMMUNITY_URL = 'https://discord.com/channels/517999856116039698/1051541847090147449'
export const DISCORD_SUPPORT_URL = 'https://discord.com/channels/517999856116039698/1575497868943302787'

/** GitHub refuse les URL de plus de ~8 Ko : au-delà de ce seuil on ne préremplit pas. */
export const MAX_PREFILLED_URL_LENGTH = 6000

export interface IssueType {
  key: string
  /** Fichier du formulaire dans .github/ISSUE_TEMPLATE */
  template: string
  label: string
  description: string
}

export const ISSUE_TYPES: IssueType[] = [
  {
    key: 'bug_client',
    template: 'bug_client.yml',
    label: 'Bug du client local',
    description: 'Le client installé chez vous ne fonctionne pas comme prévu',
  },
  {
    key: 'bug_passerelle',
    template: 'bug_passerelle.yml',
    label: 'Bug du site ou de la passerelle',
    description: 'Un problème sur myelectricaldata.fr ou son API',
  },
  {
    key: 'evolution',
    template: 'evolution.yml',
    label: 'Demande d’évolution',
    description: 'Proposer une nouvelle fonctionnalité',
  },
  {
    key: 'question',
    template: 'question.yml',
    label: 'Question ou aide',
    description: 'Quand la FAQ et la documentation n’ont pas suffi',
  },
]

/** Formulaires qui portent un champ `debug_report`. */
const TEMPLATES_WITH_REPORT = new Set(['bug_client.yml', 'bug_passerelle.yml'])

export interface IssueLink {
  url: string
  prefilled: boolean
}

export function issueLink(template: string, report?: string): IssueLink {
  if (!ISSUE_TYPES.some((t) => t.template === template)) {
    throw new Error(`Formulaire d'issue inconnu : ${template}`)
  }
  const base = `${GITHUB_REPO_URL}/issues/new?template=${encodeURIComponent(template)}`
  if (TEMPLATES_WITH_REPORT.has(template) && report && report.trim()) {
    const prefilled = `${base}&debug_report=${encodeURIComponent(report)}`
    if (prefilled.length <= MAX_PREFILLED_URL_LENGTH) return { url: prefilled, prefilled: true }
  }
  return { url: base, prefilled: false }
}
