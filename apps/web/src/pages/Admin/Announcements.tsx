import { useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { AlertTriangle, EyeOff, Loader2, Pencil, Save, Trash2, Users } from 'lucide-react'
import {
  announcementsApi,
  type AdminAnnouncement,
  type AnnouncementSeverity,
  type AnnouncementWrite,
} from '@/api/announcements'
import AnnouncementCard from '@/components/AnnouncementCard'
import { toast } from '@/stores/notificationStore'
import { isDismissible } from '@/utils/announcementDismissal'

const SEVERITIES: Record<AnnouncementSeverity, { label: string; help: string }> = {
  info: { label: 'Information', help: 'Fermée une fois pour toutes par l’utilisateur.' },
  warning: { label: 'Avertissement', help: 'Revient 7 jours après sa fermeture.' },
  end_of_support: { label: 'Fin de support', help: 'Ne peut pas être fermée.' },
}

const VERSION_PATTERN = '[0-9]+(\\.[0-9]+)*'
const VERSION_REGEX = new RegExp(`^${VERSION_PATTERN}$`)

const LABEL = 'block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1'
const HELP = 'text-xs text-gray-500 dark:text-gray-400 mt-1'
const ERROR = 'text-xs text-red-600 dark:text-red-400 mt-1'

/** Saisie du formulaire : chaînes partout, dates à l'heure locale du navigateur (`datetime-local`) */
interface FormState {
  title: string
  body: string
  severity: AnnouncementSeverity
  link: string
  beforeVersion: string
  startsAt: string
  endsAt: string
  active: boolean
}

// Inactif par défaut : rien ne s'affiche chez les utilisateurs avant une case cochée volontairement
const EMPTY_FORM: FormState = {
  title: '', body: '', severity: 'info', link: '', beforeVersion: '', startsAt: '', endsAt: '', active: false,
}

const toLocalInput = (iso: string | null) => (iso ? format(new Date(iso), "yyyy-MM-dd'T'HH:mm") : '')
const toIso = (local: string) => (local ? new Date(local).toISOString() : null)
const formatDate = (iso: string) => format(new Date(iso), 'dd/MM/yyyy HH:mm')

const toForm = (a: AdminAnnouncement): FormState => ({
  title: a.title,
  body: a.body,
  severity: a.severity,
  link: a.link ?? '',
  beforeVersion: a.before_version ?? '',
  startsAt: toLocalInput(a.starts_at),
  endsAt: toLocalInput(a.ends_at),
  active: a.active,
})

const toWrite = (form: FormState): AnnouncementWrite => ({
  title: form.title.trim(),
  body: form.body.trim(),
  severity: form.severity,
  link: form.link.trim() || null,
  before_version: form.beforeVersion.trim() || null,
  starts_at: toIso(form.startsAt),
  ends_at: toIso(form.endsAt),
  active: form.active,
})

function statusOf(a: AdminAnnouncement, now: number): { label: string; className: string } {
  const grey = 'bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-300'
  if (!a.active) return { label: 'Inactif', className: grey }
  if (a.ends_at && now >= Date.parse(a.ends_at)) return { label: 'Terminé', className: grey }
  if (a.starts_at && now < Date.parse(a.starts_at)) {
    return { label: 'Programmé', className: 'bg-blue-100 dark:bg-blue-900/30 text-blue-700 dark:text-blue-400' }
  }
  return { label: 'Affiché', className: 'bg-green-100 dark:bg-green-900/30 text-green-700 dark:text-green-400' }
}

function errorMessage(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  const first = Array.isArray(detail) ? (detail[0] as { msg?: string } | undefined)?.msg : undefined
  return first ? `${fallback} : ${first}` : fallback
}

/** Refuse aussi une réponse 200 en échec, que l'API utilise ailleurs */
function ensureSuccess<T extends { success: boolean; error?: { message?: string } }>(response: T): T {
  if (!response.success) throw new Error(response.error?.message ?? 'Réponse en échec')
  return response
}

export default function AdminAnnouncements() {
  const queryClient = useQueryClient()
  const formRef = useRef<HTMLFormElement>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [toDelete, setToDelete] = useState<AdminAnnouncement | null>(null)

  const set = <K extends keyof FormState>(field: K, value: FormState[K]) =>
    setForm((previous) => ({ ...previous, [field]: value }))

  const { data: announcements, isLoading, isError } = useQuery({
    queryKey: ['admin-announcements'],
    queryFn: async () => ensureSuccess(await announcementsApi.adminList()).data?.announcements ?? [],
    staleTime: 0,
  })

  const beforeVersion = form.beforeVersion.trim()
  const versionValid = !beforeVersion || VERSION_REGEX.test(beforeVersion)
  const windowValid = !form.startsAt || !form.endsAt || new Date(form.endsAt) > new Date(form.startsAt)

  const { data: accounts, isError: audienceError } = useQuery({
    queryKey: ['admin-announcements-audience', beforeVersion],
    queryFn: async () => ensureSuccess(await announcementsApi.audience(beforeVersion || null)).data?.accounts,
    enabled: versionValid,
    staleTime: 0,
  })

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['admin-announcements'] })
    // Le bandeau de cette page suit aussitôt
    queryClient.invalidateQueries({ queryKey: ['announcements'] })
  }

  const resetForm = () => {
    setForm(EMPTY_FORM)
    setEditingId(null)
  }

  const saveMutation = useMutation({
    mutationFn: async ({ id, data }: { id: number | null; data: AnnouncementWrite }) =>
      ensureSuccess(id === null ? await announcementsApi.create(data) : await announcementsApi.update(id, data)),
    onSuccess: () => {
      toast.success('Message enregistré')
      resetForm()
    },
    onError: (error) => toast.error(errorMessage(error, "Erreur lors de l'enregistrement")),
    onSettled: refresh,
  })

  const disableMutation = useMutation({
    // La modification remplace tout le message : renvoyer chaque champ, dates d'origine comprises
    mutationFn: async (a: AdminAnnouncement) =>
      ensureSuccess(
        await announcementsApi.update(a.id, {
          title: a.title, body: a.body, severity: a.severity, link: a.link, before_version: a.before_version,
          starts_at: a.starts_at, ends_at: a.ends_at, active: false,
        })
      ),
    onSuccess: (_response, a) => {
      toast.success('Message désactivé')
      // Formulaire ouvert sur ce message : l'enregistrer ne doit pas le réactiver
      if (a.id === editingId) set('active', false)
    },
    onError: (error) => toast.error(errorMessage(error, 'Erreur lors de la désactivation')),
    onSettled: refresh,
  })

  const deleteMutation = useMutation({
    mutationFn: async (id: number) => ensureSuccess(await announcementsApi.remove(id)),
    onSuccess: (_response, id) => {
      toast.success('Message supprimé')
      setToDelete(null)
      if (id === editingId) resetForm()
    },
    onError: (error) => toast.error(errorMessage(error, 'Erreur lors de la suppression')),
    onSettled: refresh,
  })

  const startEditing = (a: AdminAnnouncement) => {
    setEditingId(a.id)
    setForm(toForm(a))
    formRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  }

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!versionValid || !windowValid) return
    saveMutation.mutate({ id: editingId, data: toWrite(form) })
  }

  return (
    <div className="w-full space-y-6">
      <form ref={formRef} onSubmit={submit} className="card space-y-4" aria-label="Message">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white">
          {editingId === null ? 'Nouveau message' : `Modifier le message n° ${editingId}`}
        </h2>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div>
            <label htmlFor="announcement-title" className={LABEL}>Titre</label>
            <input
              id="announcement-title" type="text" className="input" required maxLength={120}
              value={form.title} onChange={(e) => set('title', e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="announcement-severity" className={LABEL}>Gravité</label>
            <select
              id="announcement-severity" className="input" value={form.severity}
              onChange={(e) => set('severity', e.target.value as AnnouncementSeverity)}
            >
              {Object.entries(SEVERITIES).map(([value, { label }]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <p className={HELP}>{SEVERITIES[form.severity].help}</p>
          </div>
        </div>

        <div>
          <label htmlFor="announcement-body" className={LABEL}>Texte</label>
          <textarea
            id="announcement-body" rows={4} className="input" required maxLength={1000}
            value={form.body} onChange={(e) => set('body', e.target.value)}
          />
          <p className={HELP}>Texte brut, {form.body.length}/1000 caractères. Les retours à la ligne sont gardés.</p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div>
            <label htmlFor="announcement-link" className={LABEL}>Lien (facultatif)</label>
            <input
              id="announcement-link" type="url" className="input" pattern="https://.+" maxLength={500}
              title="Adresse commençant par https://" placeholder="https://…"
              value={form.link} onChange={(e) => set('link', e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="announcement-version" className={LABEL}>Clients avant la version (facultatif)</label>
            <input
              id="announcement-version" type="text" className="input" placeholder="2.70.0" maxLength={32}
              value={form.beforeVersion} onChange={(e) => set('beforeVersion', e.target.value)}
              aria-invalid={!versionValid} aria-describedby="announcement-version-help"
            />
            <p id="announcement-version-help" className={versionValid ? HELP : ERROR}>
              {versionValid ? 'Vide : le message s’affiche à tout le monde.' : 'Numéro attendu, par exemple 2.70.0.'}
            </p>
          </div>
          <div>
            <label htmlFor="announcement-start" className={LABEL}>Début (facultatif)</label>
            <input
              id="announcement-start" type="datetime-local" className="input"
              value={form.startsAt} onChange={(e) => set('startsAt', e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="announcement-end" className={LABEL}>Fin (facultatif)</label>
            <input
              id="announcement-end" type="datetime-local" className="input"
              value={form.endsAt} onChange={(e) => set('endsAt', e.target.value)}
              aria-invalid={!windowValid} aria-describedby={windowValid ? undefined : 'announcement-end-error'}
            />
            {!windowValid && (
              <p id="announcement-end-error" className={ERROR}>La fin doit être postérieure au début.</p>
            )}
          </div>
        </div>

        <div>
          <p className={LABEL}>Aperçu</p>
          <AnnouncementCard
            announcement={{
              title: form.title || 'Titre du message',
              body: form.body || 'Texte du message',
              severity: form.severity,
              link: form.link.trim() || null,
            }}
            onDismiss={isDismissible(form.severity) ? () => undefined : undefined}
          />
        </div>

        <div className="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300">
          <Users size={16} className="flex-shrink-0 text-primary-600 dark:text-primary-400" aria-hidden="true" />
          <p data-testid="audience">
            {beforeVersion ? `Clients avant la version ${beforeVersion}` : 'Tout le monde'}
            {' : '}
            <strong>
              {!versionValid || audienceError ? 'nombre de comptes inconnu' : accounts === undefined ? '…' : `${accounts} compte${accounts > 1 ? 's' : ''}`}
            </strong>
            {beforeVersion && ' (client vu ces 30 derniers jours)'}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <input
            id="announcement-active" type="checkbox"
            className="w-4 h-4 text-primary-600 border-gray-300 dark:border-gray-600 rounded focus:ring-primary-500"
            checked={form.active} onChange={(e) => set('active', e.target.checked)}
          />
          <label htmlFor="announcement-active" className="text-sm text-gray-700 dark:text-gray-300 cursor-pointer">
            Actif : affiché aux utilisateurs visés dès l’enregistrement, ou à la date de début
          </label>
        </div>

        <div className="flex flex-wrap gap-3">
          <button
            type="submit" className="btn btn-primary flex items-center gap-2"
            disabled={saveMutation.isPending || !versionValid || !windowValid}
          >
            {saveMutation.isPending ? <Loader2 size={16} className="animate-spin" /> : <Save size={16} />}
            Enregistrer
          </button>
          {editingId !== null && (
            <button type="button" className="btn btn-secondary" onClick={resetForm}>Annuler</button>
          )}
        </div>
        <p className={HELP}>
          Les clients installés relisent les messages toutes les 3 heures au plus : une modification ou un retrait
          n’y est pas immédiat.
        </p>
      </form>

      <div className="card">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white mb-4">Messages enregistrés</h2>
        {isLoading ? (
          <p className="text-sm text-gray-500 dark:text-gray-400">Chargement...</p>
        ) : isError ? (
          <p className="text-sm text-red-600 dark:text-red-400">Impossible de lire les messages.</p>
        ) : !announcements?.length ? (
          <p className="text-sm text-gray-500 dark:text-gray-400">Aucun message.</p>
        ) : (
          <ul className="divide-y divide-gray-200 dark:divide-gray-700">
            {announcements.map((a) => {
              const status = statusOf(a, Date.now())
              return (
                <li
                  key={a.id} data-testid={`announcement-row-${a.id}`}
                  className="py-4 first:pt-0 last:pb-0 flex flex-col md:flex-row md:items-start gap-3"
                >
                  <div className="flex-1 min-w-0 break-words">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`px-2 py-0.5 text-xs rounded font-semibold ${status.className}`}>{status.label}</span>
                      <span className="text-xs text-gray-500 dark:text-gray-400">{SEVERITIES[a.severity]?.label ?? a.severity}</span>
                      <span className="font-medium text-gray-900 dark:text-white">{a.title}</span>
                    </div>
                    <p className="mt-1 text-sm text-gray-600 dark:text-gray-400 whitespace-pre-line">{a.body}</p>
                    <p className={HELP}>
                      {a.before_version ? `Clients avant la version ${a.before_version}` : 'Tout le monde'}
                      {a.starts_at && `, à partir du ${formatDate(a.starts_at)}`}
                      {a.ends_at && `, jusqu’au ${formatDate(a.ends_at)}`}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button" onClick={() => startEditing(a)}
                      className="btn btn-secondary text-sm flex items-center gap-2"
                    >
                      <Pencil size={16} /> Modifier
                    </button>
                    {a.active && (
                      <button
                        type="button" onClick={() => disableMutation.mutate(a)} disabled={disableMutation.isPending}
                        className="btn btn-secondary text-sm flex items-center gap-2"
                      >
                        <EyeOff size={16} /> Désactiver
                      </button>
                    )}
                    <button
                      type="button" onClick={() => setToDelete(a)} aria-label={`Supprimer « ${a.title} »`}
                      className="btn btn-secondary text-sm text-red-600 dark:text-red-400"
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {toDelete && createPortal(
        <div
          className="fixed inset-0 bg-black/50 flex items-center justify-center p-4" style={{ zIndex: 9999 }}
          onClick={() => setToDelete(null)}
        >
          <div
            role="dialog" aria-modal="true" aria-labelledby="announcement-delete-title"
            className="bg-white dark:bg-gray-800 rounded-lg max-w-md w-full p-6" onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-3 mb-4">
              <AlertTriangle className="text-red-600 dark:text-red-400" size={24} />
              <h3 id="announcement-delete-title" className="text-lg font-semibold">Supprimer le message</h3>
            </div>
            <p className="text-gray-600 dark:text-gray-400 mb-6 break-words">
              Supprimer définitivement <strong>« {toDelete.title} »</strong> ? Pour le retirer sans le perdre, désactivez-le.
            </p>
            <div className="flex gap-3">
              <button
                type="button" onClick={() => deleteMutation.mutate(toDelete.id)} disabled={deleteMutation.isPending}
                className="flex-1 btn bg-red-600 hover:bg-red-700 text-white focus:ring-red-500 flex items-center justify-center gap-2"
              >
                <Trash2 size={16} /> Supprimer
              </button>
              <button type="button" onClick={() => setToDelete(null)} className="flex-1 btn btn-secondary">Annuler</button>
            </div>
          </div>
        </div>,
        document.body
      )}
    </div>
  )
}
