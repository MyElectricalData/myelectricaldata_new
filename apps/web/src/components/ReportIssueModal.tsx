import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ClipboardCopy, Download, ExternalLink, Github, Loader2, MessageCircle, X } from 'lucide-react'
import { useAppMode } from '@/hooks/useAppMode'
import { debugApi } from '@/api/debug'
import {
  DISCORD_COMMUNITY_URL,
  DISCORD_SUPPORT_URL,
  GITHUB_REPO_URL,
  ISSUE_TYPES,
  issueLink,
} from '@/utils/githubIssue'

// MED-251 : popup « Signaler un problème » (liens d'issue, rapport de debug du client, partage admin)

interface ReportIssueModalProps {
  isOpen: boolean
  onClose: () => void
}

const EXTERNAL = { target: '_blank', rel: 'noopener noreferrer' } as const

// Éléments atteignables au clavier : sert à garder Tab dans le dialogue actif
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'

const linkClass =
  'flex items-center gap-3 p-3 rounded-lg border border-gray-200 dark:border-gray-700 hover:border-primary-400 dark:hover:border-primary-500 hover:bg-gray-50 dark:hover:bg-gray-700/40 transition-colors'

/** Infos du navigateur, ajoutées par le front : le backend du client ne les connaît pas. */
function browserInfo(): string {
  let timeZone = 'inconnu'
  try {
    timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'inconnu'
  } catch {
    // fuseau illisible : on garde « inconnu »
  }
  return [
    '== Navigateur ==',
    `Navigateur : ${navigator.userAgent}`,
    `Langue : ${navigator.language}`,
    `Fenêtre : ${window.innerWidth}x${window.innerHeight}`,
    `Fuseau : ${timeZone}`,
  ].join('\n')
}

export default function ReportIssueModal({ isOpen, onClose }: ReportIssueModalProps) {
  const { isClientMode } = useAppMode()
  const titleId = useId()

  // --- Rapport de debug (client seul) ---
  const [report, setReport] = useState<string | null>(null)
  const [reportLoading, setReportLoading] = useState(false)
  const [reportError, setReportError] = useState(false)
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)
  const previewRef = useRef<HTMLTextAreaElement>(null)
  // Numéro de la génération en cours : une réponse qui arrive après la fermeture (ou une autre demande) est ignorée
  const generationRef = useRef(0)

  // --- Partage avec un administrateur (client seul) ---
  const [sharing, setSharing] = useState<boolean | null>(null) // null = pas encore lu ou illisible
  const [sharingState, setSharingState] = useState<'loading' | 'ready' | 'unreadable'>('loading')
  const [sharingBusy, setSharingBusy] = useState(false)
  const [sharingError, setSharingError] = useState(false)
  const [confirming, setConfirming] = useState(false)

  const confirmingRef = useRef(confirming)
  confirmingRef.current = confirming

  const dialogRef = useRef<HTMLDivElement>(null)
  const confirmRef = useRef<HTMLDivElement>(null)
  const sharingBoxRef = useRef<HTMLInputElement>(null)

  // Échap ferme la confirmation d'abord, puis le popup. Tab reste dans le dialogue actif (la confirmation quand
  // elle est ouverte), jamais derrière lui : écouté sur `document`, car un focus tombé sur le body (bouton
  // retiré ou désactivé) n'émet plus rien depuis le dialogue.
  useEffect(() => {
    if (!isOpen) return
    const keepTabInside = (event: KeyboardEvent) => {
      const root = confirmingRef.current ? confirmRef.current : dialogRef.current
      if (!root) return
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE))
      const active = document.activeElement
      if (items.length === 0) {
        event.preventDefault()
        root.focus()
      } else if (event.shiftKey && (active === items[0] || active === root || !root.contains(active))) {
        event.preventDefault()
        items[items.length - 1].focus()
      } else if (!event.shiftKey && (active === items[items.length - 1] || !root.contains(active))) {
        event.preventDefault()
        items[0].focus()
      }
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Tab') keepTabInside(event)
      if (event.key !== 'Escape') return
      if (confirmingRef.current) setConfirming(false)
      else onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [isOpen, onClose])

  // Focus : dans le dialogue à l'ouverture, rendu au bouton d'origine à la fermeture
  useEffect(() => {
    if (!isOpen) return
    const origin = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialogRef.current?.focus()
    return () => origin?.focus()
  }, [isOpen])

  // La confirmation prend le focus (sur « Annuler », le geste sûr), puis le rend à la case
  useEffect(() => {
    if (confirming) {
      confirmRef.current?.querySelector<HTMLElement>('button')?.focus()
      return
    }
    if (document.activeElement === document.body) sharingBoxRef.current?.focus()
  }, [confirming])

  // L'état du partage se lit à l'ouverture, jamais avant (rien n'est collecté popup fermé)
  useEffect(() => {
    if (!isOpen || !isClientMode) return
    let cancelled = false
    setSharingState('loading')
    debugApi
      .getAdminSharing()
      .then((response) => {
        if (cancelled) return
        if (response.success && typeof response.data?.enabled === 'boolean') {
          setSharing(response.data.enabled)
          setSharingState('ready')
        } else {
          setSharingState('unreadable')
        }
      })
      .catch(() => {
        if (!cancelled) setSharingState('unreadable')
      })
    return () => {
      cancelled = true
    }
  }, [isOpen, isClientMode])

  // À la fermeture, rien ne reste en mémoire : un rapport périmé ne doit pas réapparaître
  useEffect(() => {
    if (isOpen) return
    generationRef.current += 1 // une génération encore en vol n'a plus d'écran où atterrir
    setReport(null)
    setReportLoading(false)
    setReportError(false)
    setCopied(false)
    setCopyError(false)
    setSharingError(false)
    setConfirming(false)
  }, [isOpen])

  const generateReport = useCallback(async () => {
    const ticket = ++generationRef.current
    setReportLoading(true)
    setReportError(false)
    setCopied(false)
    setCopyError(false)
    try {
      const response = await debugApi.getReport()
      const text = response.success ? response.data?.text : undefined
      if (!text) throw new Error('rapport vide')
      if (ticket === generationRef.current) setReport(`${text.trimEnd()}\n\n${browserInfo()}\n`)
    } catch {
      if (ticket === generationRef.current) {
        setReport(null)
        setReportError(true)
      }
    } finally {
      if (ticket === generationRef.current) setReportLoading(false)
    }
  }, [])

  const copyReport = async () => {
    if (report === null) return
    setCopyError(false)
    try {
      await navigator.clipboard.writeText(report)
      setCopied(true)
      return
    } catch {
      setCopied(false)
    }
    // Pas de presse-papiers (page en http:// sur le réseau local) : sélection du texte, puis copie « à l'ancienne »
    const preview = previewRef.current
    preview?.focus()
    preview?.select()
    let copiedByCommand = false
    try {
      copiedByCommand = typeof document.execCommand === 'function' && document.execCommand('copy')
    } catch {
      // refusée aussi : reste la copie manuelle sur le texte sélectionné
    }
    setCopied(copiedByCommand)
    setCopyError(!copiedByCommand)
  }

  const downloadReport = () => {
    if (report === null) return
    const blob = new Blob([report], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `debug-report-${new Date().toISOString().slice(0, 10)}.txt`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  // Relit l'état sur la passerelle ; illisible : la case n'affirme plus rien plutôt que d'afficher un état périmé
  const readSharing = async () => {
    try {
      const response = await debugApi.getAdminSharing()
      if (response.success && typeof response.data?.enabled === 'boolean') {
        setSharing(response.data.enabled)
        setSharingState('ready')
        return
      }
    } catch {
      // traité comme illisible, ci-dessous
    }
    setSharing(null)
    setSharingState('unreadable')
  }

  const writeSharing = async (enabled: boolean) => {
    setSharingBusy(true)
    setSharingError(false)
    try {
      const response = await debugApi.setAdminSharing(enabled)
      if (!response.success || typeof response.data?.enabled !== 'boolean') throw new Error('réponse illisible')
      // L'état affiché est celui de la passerelle, pas celui demandé (un autre appareil a pu changer entre-temps)
      setSharing(response.data.enabled)
    } catch {
      // Résultat inconnu (la réponse a pu se perdre APRÈS l'écriture) : on relit au lieu de garder l'ancienne valeur
      setSharingError(true)
      await readSharing()
    } finally {
      setSharingBusy(false)
      setConfirming(false)
    }
  }

  const onToggleSharing = () => {
    if (sharing) void writeSharing(false) // révoquer ne demande pas de confirmation
    else setConfirming(true)
  }

  if (!isOpen) return null

  const bugClientPrefilled = report !== null && issueLink('bug_client.yml', report).prefilled

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />

      <div
        ref={dialogRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="outline-none relative bg-white dark:bg-gray-800 rounded-2xl shadow-2xl max-w-xl w-full max-h-[90vh] overflow-y-auto animate-fade-in-up"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between gap-4 px-6 py-4 bg-white dark:bg-gray-800 border-b border-gray-200 dark:border-gray-700 rounded-t-2xl">
          <div className="flex items-center gap-3">
            <Github size={24} className="text-gray-700 dark:text-gray-200" aria-hidden="true" />
            <h3 id={titleId} className="text-xl font-bold text-gray-900 dark:text-white">
              Signaler un problème
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full hover:bg-gray-100 dark:hover:bg-gray-700 transition-colors"
            aria-label="Fermer"
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>

        <div className="p-6 space-y-6">
          {/* Dépôt */}
          <a href={GITHUB_REPO_URL} {...EXTERNAL} className={linkClass}>
            <Github size={20} className="flex-shrink-0" aria-hidden="true" />
            <span className="flex-1">
              <span className="block font-medium text-gray-900 dark:text-white">Voir le dépôt GitHub</span>
              <span className="block text-sm text-gray-600 dark:text-gray-400">Code, issues ouvertes et versions</span>
            </span>
            <ExternalLink size={16} className="flex-shrink-0 text-gray-400" aria-hidden="true" />
          </a>

          {/* Rapport de debug : le client seul le connaît */}
          {isClientMode && (
            <section className="space-y-3" aria-label="Rapport de debug">
              <h4 className="font-semibold text-gray-900 dark:text-white">Joindre un rapport</h4>
              <p className="text-sm text-gray-600 dark:text-gray-400">
                Versions, état des synchronisations et dernières erreurs, avec secrets et numéros de PDL masqués. Rien n’est
                envoyé : vous relisez le texte, puis vous le copiez ou le téléchargez.
              </p>
              {report === null ? (
                <button
                  type="button"
                  onClick={generateReport}
                  disabled={reportLoading}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary-600 hover:bg-primary-700 text-white font-medium transition-colors disabled:opacity-60"
                >
                  {reportLoading && <Loader2 size={16} className="animate-spin" aria-hidden="true" />}
                  Générer le rapport de debug
                </button>
              ) : (
                <div className="space-y-3">
                  <textarea
                    ref={previewRef}
                    aria-label="Rapport de debug"
                    value={report}
                    onChange={(event) => {
                      setReport(event.target.value)
                      setCopied(false)
                      setCopyError(false)
                    }}
                    rows={10}
                    spellCheck={false}
                    className="w-full font-mono text-xs p-3 rounded-lg border border-gray-300 dark:border-gray-600 bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100"
                  />
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    Une issue GitHub est publique : relisez ce texte, vous pouvez le modifier avant de l’utiliser.
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={copyReport}
                      className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-gray-300 dark:border-gray-600 hover:bg-gray-100 dark:hover:bg-gray-700 text-sm"
                    >
                      <ClipboardCopy size={16} aria-hidden="true" />
                      Copier le rapport
                    </button>
                    <button
                      type="button"
                      onClick={downloadReport}
                      className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-gray-300 dark:border-gray-600 hover:bg-gray-100 dark:hover:bg-gray-700 text-sm"
                    >
                      <Download size={16} aria-hidden="true" />
                      Télécharger (.txt)
                    </button>
                    <button
                      type="button"
                      onClick={generateReport}
                      disabled={reportLoading}
                      className="px-3 py-1.5 rounded-lg text-sm text-primary-600 dark:text-primary-400 hover:underline disabled:opacity-60"
                    >
                      Actualiser
                    </button>
                  </div>
                  {copied && (
                    <p role="status" className="text-sm text-green-600 dark:text-green-400">
                      Rapport copié dans le presse-papiers.
                    </p>
                  )}
                  {copyError && (
                    <p role="alert" className="text-sm text-amber-700 dark:text-amber-400">
                      Copie automatique indisponible (le navigateur la bloque sur une page en http:// ouverte depuis le réseau
                      local). Le texte est sélectionné : copiez-le avec Ctrl+C (⌘C sur Mac).
                    </p>
                  )}
                  {!bugClientPrefilled && (
                    <p className="text-sm text-amber-700 dark:text-amber-400">
                      Le rapport est trop long pour être prérempli : copiez-le, puis collez le rapport dans le champ
                      « Rapport de debug » du formulaire.
                    </p>
                  )}
                </div>
              )}
              {reportError && (
                <p role="alert" className="text-sm text-red-600 dark:text-red-400">
                  Impossible de générer le rapport de debug. Vérifiez que le client est démarré, puis réessayez.
                </p>
              )}
            </section>
          )}

          {/* Types d'issue */}
          <section className="space-y-2" aria-label="Créer une issue">
            <h4 className="font-semibold text-gray-900 dark:text-white">Créer une issue</h4>
            {ISSUE_TYPES.map((type) => {
              const { url, prefilled } = issueLink(type.template, report ?? undefined)
              return (
                <a key={type.key} href={url} {...EXTERNAL} className={linkClass}>
                  <span className="flex-1">
                    <span className="block font-medium text-gray-900 dark:text-white">{type.label}</span>
                    <span className="block text-sm text-gray-600 dark:text-gray-400">
                      {type.description}
                      {prefilled ? ' · rapport prérempli' : ''}
                    </span>
                  </span>
                  <ExternalLink size={16} className="flex-shrink-0 text-gray-400" aria-hidden="true" />
                </a>
              )
            })}
          </section>

          {/* Discord */}
          <section className="space-y-2" aria-label="Discord">
            <h4 className="font-semibold text-gray-900 dark:text-white">Besoin d’aide rapidement ?</h4>
            <a href={DISCORD_COMMUNITY_URL} {...EXTERNAL} className={linkClass}>
              <MessageCircle size={20} className="flex-shrink-0 text-indigo-500" aria-hidden="true" />
              <span className="flex-1">
                <span className="block font-medium text-gray-900 dark:text-white">Communauté Discord #myelectricaldata</span>
                <span className="block text-sm text-gray-600 dark:text-gray-400">Échanger avec les autres utilisateurs</span>
              </span>
              <ExternalLink size={16} className="flex-shrink-0 text-gray-400" aria-hidden="true" />
            </a>
            <a href={DISCORD_SUPPORT_URL} {...EXTERNAL} className={linkClass}>
              <MessageCircle size={20} className="flex-shrink-0 text-indigo-500" aria-hidden="true" />
              <span className="flex-1">
                <span className="block font-medium text-gray-900 dark:text-white">Support MyElectricalData AI</span>
                <span className="block text-sm text-gray-600 dark:text-gray-400">
                  Forum Discord : l’assistant répond à partir de la documentation
                </span>
              </span>
              <ExternalLink size={16} className="flex-shrink-0 text-gray-400" aria-hidden="true" />
            </a>
          </section>

          {/* Partage avec un administrateur */}
          <section className="space-y-2" aria-label="Partage avec un administrateur">
            <h4 className="font-semibold text-gray-900 dark:text-white">Aider à diagnostiquer</h4>
            {isClientMode ? (
              <>
                <label className="flex items-start gap-3 cursor-pointer">
                  <input
                    ref={sharingBoxRef}
                    type="checkbox"
                    checked={sharing === true}
                    disabled={sharingState !== 'ready' || sharingBusy}
                    onChange={onToggleSharing}
                    className="mt-1 h-4 w-4"
                  />
                  <span className="text-sm text-gray-700 dark:text-gray-300">
                    Partager mes données avec un administrateur
                    <span className="block text-xs text-gray-500 dark:text-gray-400">
                      Permet à un administrateur de la passerelle de voir vos données pour vous aider. Révocable à tout moment.
                    </span>
                  </span>
                </label>
                {sharingState === 'unreadable' && (
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    État du partage illisible pour le moment (passerelle injoignable).
                  </p>
                )}
                {sharingError && (
                  <p role="alert" className="text-sm text-red-600 dark:text-red-400">
                    La passerelle n’a pas confirmé la modification du partage. Vérifiez l’état de la case avant de réessayer.
                  </p>
                )}
              </>
            ) : (
              <p className="text-sm text-gray-600 dark:text-gray-400">
                Pour qu’un administrateur puisse consulter vos données, activez le partage dans{' '}
                <Link to="/settings" onClick={onClose} className="text-primary-600 dark:text-primary-400 hover:underline">
                  Mon compte
                </Link>
                .
              </p>
            )}
          </section>
        </div>
      </div>

      {/* Confirmation hors de la boîte qui défile (overflow-y-auto) : en `absolute` dedans, elle restait accrochée en haut du contenu */}
      {confirming && (
        <div className="absolute inset-0 z-20 flex items-center justify-center p-4 bg-black/50">
          <div
            ref={confirmRef}
            tabIndex={-1}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby={`${titleId}-confirm`}
            className="bg-white dark:bg-gray-800 rounded-xl shadow-xl p-5 max-w-md w-full space-y-3"
          >
            <h4 id={`${titleId}-confirm`} className="font-semibold text-gray-900 dark:text-white">
              Partager vos données avec un administrateur ?
            </h4>
            <p className="text-sm text-gray-700 dark:text-gray-300">
              Les administrateurs de la passerelle pourront voir vos PDL, vos données de consommation et de production en
              cache, ainsi que votre contrat (offre, puissance, heures creuses). Ils ne voient ni vos mots de passe ni
              votre configuration locale.
            </p>
            <p className="text-sm text-gray-700 dark:text-gray-300">
              Vous pouvez le révoquer à tout moment en décochant la case : l’accès s’arrête aussitôt.
            </p>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setConfirming(false)}
                disabled={sharingBusy}
                className="px-4 py-2 rounded-lg border border-gray-300 dark:border-gray-600 hover:bg-gray-100 dark:hover:bg-gray-700"
              >
                Annuler
              </button>
              <button
                type="button"
                onClick={() => void writeSharing(true)}
                disabled={sharingBusy}
                className="px-4 py-2 rounded-lg bg-primary-600 hover:bg-primary-700 text-white font-medium disabled:opacity-60"
              >
                Activer le partage
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
