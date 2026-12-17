import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import ReportIssueModal from '../ReportIssueModal'
import { useAppMode } from '@/hooks/useAppMode'
import { debugApi } from '@/api/debug'
import {
  DISCORD_COMMUNITY_URL,
  DISCORD_SUPPORT_URL,
  GITHUB_REPO_URL,
  ISSUE_TYPES,
  MAX_PREFILLED_URL_LENGTH,
} from '@/utils/githubIssue'

// MED-251 : popup « Signaler un problème » (liens d'issue, rapport de debug, partage admin)

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))
vi.mock('@/api/debug', () => ({
  debugApi: {
    getReport: vi.fn(),
    getAdminSharing: vi.fn(),
    setAdminSharing: vi.fn(),
  },
}))

const RAPPORT = '## Versions\n- app: 2.11.0\n\n## Dernières erreurs\n- PDL 0122…9129 : timeout'

const renderModal = (mode: 'client' | 'server', onClose = vi.fn()) => {
  vi.mocked(useAppMode).mockReturnValue({ mode, isClientMode: mode === 'client', isServerMode: mode === 'server' })
  render(
    <MemoryRouter>
      <ReportIssueModal isOpen onClose={onClose} />
    </MemoryRouter>
  )
  return { onClose, user: userEvent.setup() }
}

// jsdom n'implémente pas Blob#text()
const lireBlob = (blob: Blob) =>
  new Promise<string>((resolve, reject) => {
    const lecteur = new FileReader()
    lecteur.onload = () => resolve(String(lecteur.result))
    lecteur.onerror = () => reject(lecteur.error)
    lecteur.readAsText(blob)
  })

const echappe = (texte: string) => new RegExp(texte.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i')
const lien = (nom: string | RegExp) => screen.getByRole('link', { name: nom })

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(debugApi.getReport).mockResolvedValue({ success: true, data: { text: RAPPORT } })
  vi.mocked(debugApi.getAdminSharing).mockResolvedValue({ success: true, data: { enabled: false } })
  vi.mocked(debugApi.setAdminSharing).mockResolvedValue({ success: true, data: { enabled: true } })
})

afterEach(() => vi.restoreAllMocks())

describe('fermée', () => {
  it('ne rend rien et ne collecte rien', () => {
    vi.mocked(useAppMode).mockReturnValue({ mode: 'client', isClientMode: true, isServerMode: false })
    render(
      <MemoryRouter>
        <ReportIssueModal isOpen={false} onClose={vi.fn()} />
      </MemoryRouter>
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(debugApi.getReport).not.toHaveBeenCalled()
    expect(debugApi.getAdminSharing).not.toHaveBeenCalled()
  })
})

describe.each(['client', 'server'] as const)('liens et fermeture en mode %s', (mode) => {
  it('affiche le dialogue avec le dépôt GitHub', () => {
    renderModal(mode)
    expect(screen.getByRole('dialog', { name: /Signaler un problème/i })).toBeInTheDocument()
    const depot = lien(/dépôt GitHub|Voir le dépôt|Page GitHub/i)
    expect(depot).toHaveAttribute('href', GITHUB_REPO_URL)
  })

  it('propose les quatre types d’issue vers le bon formulaire', () => {
    renderModal(mode)
    for (const type of ISSUE_TYPES) {
      expect(lien(echappe(type.label))).toHaveAttribute(
        'href',
        `${GITHUB_REPO_URL}/issues/new?template=${type.template}`
      )
    }
  })

  it('propose la communauté et le support Discord', () => {
    renderModal(mode)
    expect(lien(/communauté/i)).toHaveAttribute('href', DISCORD_COMMUNITY_URL)
    expect(lien(/support/i)).toHaveAttribute('href', DISCORD_SUPPORT_URL)
  })

  it('tous les liens externes s’ouvrent dans un nouvel onglet sans opener', () => {
    renderModal(mode)
    const externes = within(screen.getByRole('dialog'))
      .getAllByRole('link')
      .filter((a) => a.getAttribute('href')?.startsWith('https://'))
    expect(externes.length).toBeGreaterThanOrEqual(7)
    for (const a of externes) {
      expect(a).toHaveAttribute('target', '_blank')
      expect(a.getAttribute('rel')).toMatch(/noopener/)
      expect(a.getAttribute('rel')).toMatch(/noreferrer/)
    }
  })

  it('se ferme par le bouton Fermer et par Échap', async () => {
    const { onClose, user } = renderModal(mode)
    await user.click(screen.getByRole('button', { name: /Fermer/i }))
    expect(onClose).toHaveBeenCalledTimes(1)
    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(2)
  })
})

describe('rapport de debug : mode client', () => {
  it('ne génère rien tant qu’on ne le demande pas', () => {
    renderModal('client')
    expect(screen.getByRole('button', { name: /Générer le rapport de debug/i })).toBeInTheDocument()
    expect(debugApi.getReport).not.toHaveBeenCalled()
    expect(screen.queryByRole('textbox', { name: /rapport/i })).not.toBeInTheDocument()
  })

  it('montre un aperçu (serveur + navigateur) avant toute copie', async () => {
    const { user } = renderModal('client')

    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))

    const apercu = await screen.findByRole('textbox', { name: /rapport/i })
    expect(debugApi.getReport).toHaveBeenCalledTimes(1)
    const texte = (apercu as HTMLTextAreaElement).value
    expect(texte).toContain(RAPPORT)
    expect(texte).toContain(navigator.userAgent) // infos navigateur ajoutées par le front
    expect(texte).toContain(navigator.language)
  })

  it('Copier met dans le presse-papiers exactement le texte de l’aperçu', async () => {
    const { user } = renderModal('client')
    // userEvent.setup() installe son propre presse-papiers : on lit ce qu'il a reçu
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    const apercu = (await screen.findByRole('textbox', { name: /rapport/i })) as HTMLTextAreaElement

    await user.click(screen.getByRole('button', { name: /Copier/i }))

    expect(await navigator.clipboard.readText()).toBe(apercu.value)
    expect(await screen.findByText(/copié/i)).toBeInTheDocument()
  })

  it('Télécharger produit un fichier .txt du même texte', async () => {
    const blobs: Blob[] = []
    URL.createObjectURL = vi.fn((blob: Blob | MediaSource) => {
      blobs.push(blob as Blob)
      return 'blob:rapport'
    })
    URL.revokeObjectURL = vi.fn()
    let nom = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      nom = this.download
    })
    const { user } = renderModal('client')
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    const apercu = (await screen.findByRole('textbox', { name: /rapport/i })) as HTMLTextAreaElement

    await user.click(screen.getByRole('button', { name: /Télécharger/i }))

    expect(nom).toMatch(/^debug-report.*\.txt$/)
    expect(blobs).toHaveLength(1)
    expect(blobs[0].type).toMatch(/^text\/plain/)
    expect(await lireBlob(blobs[0])).toBe(apercu.value)
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:rapport')
  })

  it('préremplit le champ debug_report du formulaire de bug client quand le rapport est court', async () => {
    const { user } = renderModal('client')
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    const apercu = (await screen.findByRole('textbox', { name: /rapport/i })) as HTMLTextAreaElement

    const href = lien(echappe(ISSUE_TYPES[0].label)).getAttribute('href')!
    const url = new URL(href)
    expect(url.searchParams.get('template')).toBe('bug_client.yml')
    expect(url.searchParams.get('debug_report')).toBe(apercu.value)
    expect(screen.queryByText(/collez le rapport/i)).not.toBeInTheDocument()
  })

  it('rapport trop long : lien sans préremplissage et consigne de coller le rapport', async () => {
    vi.mocked(debugApi.getReport).mockResolvedValue({ success: true, data: { text: 'ligne de log\n'.repeat(3000) } })
    const { user } = renderModal('client')
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    await screen.findByRole('textbox', { name: /rapport/i })

    const href = lien(echappe(ISSUE_TYPES[0].label)).getAttribute('href')!
    expect(href).not.toContain('debug_report')
    expect(href.length).toBeLessThanOrEqual(MAX_PREFILLED_URL_LENGTH)
    expect(screen.getByText(/collez le rapport/i)).toBeInTheDocument()
  })

  it('erreur du backend : message clair, aucun aperçu', async () => {
    vi.mocked(debugApi.getReport).mockRejectedValue(new Error('Network Error'))
    const { user } = renderModal('client')

    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/rapport/i)
    expect(screen.queryByRole('textbox', { name: /rapport/i })).not.toBeInTheDocument()
  })

  it('réponse sans succès : même traitement qu’une erreur', async () => {
    vi.mocked(debugApi.getReport).mockResolvedValue({ success: false, error: { code: 'X', message: 'KO' } })
    const { user } = renderModal('client')

    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))

    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /rapport/i })).not.toBeInTheDocument()
  })
})

describe('mode serveur', () => {
  it('ne propose ni rapport de debug ni partage par le client', () => {
    renderModal('server')
    expect(screen.queryByRole('button', { name: /Générer le rapport de debug/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /administrateur/i })).not.toBeInTheDocument()
    expect(debugApi.getReport).not.toHaveBeenCalled()
    expect(debugApi.getAdminSharing).not.toHaveBeenCalled()
  })

  it('renvoie vers Mon compte pour le partage avec un administrateur', () => {
    renderModal('server')
    expect(lien(/Mon compte/i)).toHaveAttribute('href', '/settings')
  })
})

describe('partage avec un administrateur : mode client', () => {
  it('lit l’état à l’ouverture et l’affiche', async () => {
    vi.mocked(debugApi.getAdminSharing).mockResolvedValue({ success: true, data: { enabled: true } })
    renderModal('client')

    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeChecked())
    expect(debugApi.getAdminSharing).toHaveBeenCalledTimes(1)
  })

  it('activer demande confirmation en expliquant l’impact, sans rien envoyer avant', async () => {
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())

    await user.click(case_)

    const confirmation = await screen.findByRole('alertdialog')
    const texte = confirmation.textContent ?? ''
    for (const mot of [/PDL/, /consommation/i, /production/i, /contrat/i, /administrateurs?/i, /révoquer|désactiver/i]) {
      expect(texte).toMatch(mot)
    }
    expect(debugApi.setAdminSharing).not.toHaveBeenCalled()
    expect(case_).not.toBeChecked()
  })

  it('confirmer envoie l’état voulu (activé) et l’affiche', async () => {
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    await user.click(case_)

    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Activer le partage$/i }))

    await waitFor(() => expect(debugApi.setAdminSharing).toHaveBeenCalledWith(true))
    expect(debugApi.setAdminSharing).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(case_).toBeChecked())
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('annuler ne change rien', async () => {
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    await user.click(case_)

    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Annuler$/i }))

    expect(debugApi.setAdminSharing).not.toHaveBeenCalled()
    expect(case_).not.toBeChecked()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('révoquer se fait en un clic, sans confirmation', async () => {
    vi.mocked(debugApi.getAdminSharing).mockResolvedValue({ success: true, data: { enabled: true } })
    vi.mocked(debugApi.setAdminSharing).mockResolvedValue({ success: true, data: { enabled: false } })
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeChecked())

    await user.click(case_)

    await waitFor(() => expect(debugApi.setAdminSharing).toHaveBeenCalledWith(false))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(case_).not.toBeChecked())
  })

  it('affiche l’état RÉEL rendu par la passerelle, pas celui demandé', async () => {
    vi.mocked(debugApi.setAdminSharing).mockResolvedValue({ success: true, data: { enabled: false } }) // course
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    await user.click(case_)

    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Activer le partage$/i }))

    await waitFor(() => expect(debugApi.setAdminSharing).toHaveBeenCalled())
    await waitFor(() => expect(case_).not.toBeChecked())
  })

  it('échec de l’écriture : alerte, état inchangé', async () => {
    vi.mocked(debugApi.setAdminSharing).mockRejectedValue(new Error('502'))
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    await user.click(case_)

    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Activer le partage$/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/partage/i)
    expect(case_).not.toBeChecked()
  })

  it('état illisible : la case est désactivée au lieu de mentir', async () => {
    vi.mocked(debugApi.getAdminSharing).mockRejectedValue(new Error('502'))
    renderModal('client')

    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeDisabled())
  })
})

// --- Revue MED-251 : cas que la première série ne couvrait pas ---

const renderRouvrable = (isOpen: boolean) => {
  vi.mocked(useAppMode).mockReturnValue({ mode: 'client', isClientMode: true, isServerMode: false })
  const onClose = vi.fn()
  const arbre = (ouvert: boolean) => (
    <MemoryRouter>
      <button type="button">Déclencheur</button>
      <ReportIssueModal isOpen={ouvert} onClose={onClose} />
    </MemoryRouter>
  )
  const rendu = render(arbre(isOpen))
  return { ...rendu, definir: (ouvert: boolean) => rendu.rerender(arbre(ouvert)), user: userEvent.setup() }
}

describe('revue : écriture dont le résultat est inconnu', () => {
  it('relit la passerelle : l’activation a eu lieu malgré la réponse perdue', async () => {
    vi.mocked(debugApi.setAdminSharing).mockRejectedValue(new Error('réseau coupé'))
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    vi.mocked(debugApi.getAdminSharing).mockResolvedValue({ success: true, data: { enabled: true } }) // relecture

    await user.click(case_)
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Activer le partage$/i }))

    await waitFor(() => expect(debugApi.getAdminSharing).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(case_).toBeChecked())
  })

  it('relecture impossible : la case n’affirme plus rien et le dit', async () => {
    vi.mocked(debugApi.setAdminSharing).mockRejectedValue(new Error('réseau coupé'))
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    vi.mocked(debugApi.getAdminSharing).mockRejectedValue(new Error('réseau coupé'))

    await user.click(case_)
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Activer le partage$/i }))

    await waitFor(() => expect(case_).toBeDisabled())
    expect(screen.getByText(/illisible/i)).toBeInTheDocument()
    expect(case_).not.toBeChecked()
  })
})

describe('revue : copie sans presse-papiers (client en HTTP sur le réseau local)', () => {
  it('sélectionne le texte et explique la copie manuelle, sans accuser le client', async () => {
    const { user } = renderModal('client')
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    const apercu = (await screen.findByRole('textbox', { name: /rapport/i })) as HTMLTextAreaElement
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('contexte non sécurisé'))

    await user.click(screen.getByRole('button', { name: /Copier/i }))

    const alerte = await screen.findByRole('alert')
    expect(alerte).toHaveTextContent(/copie automatique indisponible/i)
    expect(alerte).not.toHaveTextContent(/client est démarré/i)
    expect(apercu.selectionStart).toBe(0)
    expect(apercu.selectionEnd).toBe(apercu.value.length)
    expect(screen.queryByText(/copié/i)).not.toBeInTheDocument()
  })
})

describe('revue : clavier et focus', () => {
  it('place le focus dans le dialogue, le contient, puis le rend au déclencheur', async () => {
    const { user, definir } = renderRouvrable(false)
    const declencheur = screen.getByRole('button', { name: 'Déclencheur' })
    declencheur.focus()

    definir(true)
    const dialogue = await screen.findByRole('dialog')
    await waitFor(() => expect(dialogue).toContainElement(document.activeElement as HTMLElement))

    const focalisables = Array.from(
      dialogue.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled])')
    )
    focalisables[focalisables.length - 1].focus()
    await user.tab()
    expect(document.activeElement).toBe(focalisables[0]) // Tab au dernier : retour au premier
    await user.tab({ shift: true })
    expect(document.activeElement).toBe(focalisables[focalisables.length - 1]) // Maj+Tab au premier : dernier

    definir(false)
    await waitFor(() => expect(declencheur).toHaveFocus())
  })
})

describe('revue : focus tombé sur le body (élément désactivé ou retiré)', () => {
  it('Tab ramène le focus dans le dialogue au lieu de partir derrière lui', async () => {
    const { user } = renderRouvrable(true)
    const dialogue = await screen.findByRole('dialog')
    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    await screen.findByRole('textbox', { name: /rapport/i }) // le bouton cliqué a disparu : le focus est sur le body
    ;(document.activeElement as HTMLElement | null)?.blur()
    expect(document.body).toHaveFocus()

    await user.tab()
    expect(dialogue).toContainElement(document.activeElement as HTMLElement)
    ;(document.activeElement as HTMLElement | null)?.blur()
    await user.tab({ shift: true })
    expect(dialogue).toContainElement(document.activeElement as HTMLElement)
  })
})

describe('revue : confirmation du partage et défilement du popup', () => {
  it('la confirmation est hors de la boîte qui défile, sinon elle reste accrochée en haut du contenu', async () => {
    const { user } = renderModal('client')
    const case_ = await screen.findByRole('checkbox', { name: /administrateur/i })
    await waitFor(() => expect(case_).toBeEnabled())
    await user.click(case_)

    const confirmation = await screen.findByRole('alertdialog')
    const boite = screen.getByRole('dialog', { name: 'Signaler un problème' })
    expect(boite).not.toContainElement(confirmation)
    // le fond assombri de la confirmation couvre l'écran (position fixe ou absolue sur le conteneur plein écran)
    expect(confirmation.parentElement?.className).toMatch(/inset-0/)
  })
})

describe('revue : génération terminée après la fermeture', () => {
  it('le rapport tardif ne réapparaît pas à l’ouverture suivante', async () => {
    let livrer: (valeur: { success: boolean; data: { text: string } }) => void = () => undefined
    vi.mocked(debugApi.getReport).mockReturnValue(new Promise((resolve) => (livrer = resolve)))
    const { user, definir } = renderRouvrable(true)

    await user.click(screen.getByRole('button', { name: /Générer le rapport de debug/i }))
    definir(false)
    livrer({ success: true, data: { text: RAPPORT } })
    await new Promise((resolve) => setTimeout(resolve, 20))
    definir(true)

    expect(await screen.findByRole('button', { name: /Générer le rapport de debug/i })).toBeEnabled()
    expect(screen.queryByRole('textbox', { name: /rapport/i })).not.toBeInTheDocument()
  })
})
