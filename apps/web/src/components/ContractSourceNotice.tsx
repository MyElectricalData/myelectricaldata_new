import type { ContractSource } from '@/types/api'

interface ContractSourceNoticeProps {
  source?: ContractSource<unknown> | null
  /** Valeur d'Enedis lisible, « 9 kVA » ou « 23h54-8h54 » */
  enedisLabel: string
  testId: string
  /** La carte porte une valeur ; sinon il n'y a rien à garder */
  hasValue: boolean
  /** PDL partagé : la saisie est celle du propriétaire, et rien ne se modifie ici */
  isReadOnly: boolean
  isBusy: boolean
  onKeep: () => void
  onUseEnedis: () => void
}

const frenchDate = (isoDate: string) => isoDate.slice(0, 10).split('-').reverse().join('/')

const buttonClass = 'px-2 py-1 font-medium text-blue-700 dark:text-blue-300 border border-blue-300 dark:border-blue-700 rounded hover:bg-blue-50 dark:hover:bg-blue-900/30 disabled:opacity-50 disabled:cursor-not-allowed'

/**
 * Client : dit d'où vient la puissance ou les plages quand il y a quelque chose à savoir, soit une saisie suivie
 * partout, soit des exports qui suivent Enedis alors que la carte porte une autre valeur (MED-295).
 */
export default function ContractSourceNotice({
  source, enedisLabel, testId, hasValue, isReadOnly, isBusy, onKeep, onUseEnedis,
}: ContractSourceNoticeProps) {
  if (!source) return null
  const isManual = source.source === 'manual'
  if (!isManual && !source.differs) return null

  const isWarning = source.differs && (!isManual || source.enedis_changed)
  return (
    <div
      data-testid={testId}
      className={`text-xs space-y-1.5 ${isWarning ? 'text-amber-700 dark:text-amber-300' : 'text-gray-500 dark:text-gray-400'}`}
    >
      {isManual && (
        <p>
          {isReadOnly ? 'Saisie du propriétaire' : 'Votre saisie'}
          {source.since && ` du ${frenchDate(source.since)}`}, utilisée partout, exports compris.
        </p>
      )}
      {source.differs && (
        <p>
          {!isManual ? 'Les exports utilisent la valeur Enedis : '
            : source.enedis_changed ? 'Enedis a changé depuis votre saisie : '
              : 'Enedis indique '}
          {enedisLabel}
        </p>
      )}
      {source.differs && !isReadOnly && (
        <div className="flex flex-wrap gap-2">
          {!isManual && hasValue && (
            <button type="button" onClick={onKeep} disabled={isBusy} className={buttonClass}>Garder ma valeur partout</button>
          )}
          <button type="button" onClick={onUseEnedis} disabled={isBusy} className={buttonClass}>
            {isManual ? 'Revenir à Enedis' : "Prendre celle d'Enedis"}
          </button>
        </div>
      )}
    </div>
  )
}
