// Hook pour l'import JSON IA : validation, matching, deduplication
// Extrait de AllOffers.tsx lignes 825-1429

import { useRef } from 'react'
import type { EnergyOffer } from '@/api/energy'
import { offersWithHistoryQueryOptions } from '@/api/energyQueries'
import { toast } from '@/stores/notificationStore'
import { formatParisDay, parisDay } from '@/utils/offerDates'
import { getFieldKeysForOfferType, getCleanOfferName } from '../utils/offerPricing'
import { dayBefore, findLaterOpenGrid, findOffersByName, findOpenGridToClose, removeClosures } from '../utils/gridReplacement'
import type { AIImportDetail, EditedOffersMap, NewPowerData } from '../types'
import type { AllOffersState } from './useAllOffersState'

// Types supportés par le simulateur et le backend
const SUPPORTED_TYPES = ['BASE', 'BASE_WEEKEND', 'HC_HP', 'HC_NUIT_WEEKEND', 'HC_WEEKEND', 'TEMPO', 'EJP', 'SEASONAL']

// Types non intégrés au simulateur mais acceptés dans le JSON avec conversion automatique
const UNSUPPORTED_TYPE_CONVERSIONS: Record<string, string> = {
  'ZEN_WEEK_END': 'BASE_WEEKEND',
  'ZEN_WEEK_END_HP_HC': 'HC_WEEKEND',
  'ZEN_FLEX': 'SEASONAL',
}

// Mapping des types synonymes entre IA et base
const TYPE_SYNONYMS: Record<string, string[]> = {
  'ZEN_WEEK_END': ['BASE_WEEKEND'],
  'BASE_WEEKEND': ['ZEN_WEEK_END'],
  'ZEN_WEEK_END_HP_HC': ['HC_WEEKEND', 'HC_NUIT_WEEKEND'],
  'HC_WEEKEND': ['ZEN_WEEK_END_HP_HC'],
  'HC_NUIT_WEEKEND': ['ZEN_WEEK_END_HP_HC'],
  'ZEN_FLEX': ['SEASONAL'],
  'SEASONAL': ['ZEN_FLEX'],
}

const KNOWN_TYPES = [...SUPPORTED_TYPES, ...Object.keys(UNSUPPORTED_TYPE_CONVERSIONS)]

// Clés valides dans le JSON
const VALID_OFFER_KEYS = ['offer_name', 'offer_type', 'valid_from', 'valid_until', 'special_conditions', 'warning', 'deprecated', 'power_variants']
const ALL_VALID_VARIANT_KEYS = ['power_kva', 'subscription_price', 'base_price', 'base_price_weekend', 'hc_price', 'hp_price', 'hc_price_weekend', 'hp_price_weekend', 'hc_price_summer', 'hp_price_summer', 'hc_price_winter', 'hp_price_winter', 'tempo_blue_hc', 'tempo_blue_hp', 'tempo_white_hc', 'tempo_white_hp', 'tempo_red_hc', 'tempo_red_hp', 'ejp_normal', 'ejp_peak']
const VALID_ROOT_KEYS = ['provider_name', 'data_source', 'extraction_date', 'offers']

// Date seule, ou instant avec son fuseau
const CERTAIN_DAY = /^\d{4}-\d{2}-\d{2}$|(Z|[+-]\d{2}:?\d{2})$/i

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AIJsonOffer = any

/** Deux entrées du fichier décrivent-elles la même grille ? Une grille historique ne vaut que pour sa période exacte. */
function isSamePeriod(a: AIJsonOffer, b: AIJsonOffer): boolean {
  const [fromA, fromB] = [parisDay(a.valid_from), parisDay(b.valid_from)]
  const isHistorical = [a, b].some(o => o.valid_until || o.deprecated === true)
  if (isHistorical) return fromA === fromB && parisDay(a.valid_until) === parisDay(b.valid_until)
  return !fromA || !fromB || fromA === fromB
}

/** Le fichier porte-t-il aussi la grille en vigueur de cette offre ? */
function hasOpenGrid(offers: AIJsonOffer[], offer: AIJsonOffer): boolean {
  const key = (o: AIJsonOffer) =>
    `${UNSUPPORTED_TYPE_CONVERSIONS[o.offer_type] ?? o.offer_type}##${getCleanOfferName(String(o.offer_name)).toLowerCase()}`
  return offers.some(o => o.deprecated !== true && !o.valid_until && o.power_variants?.length > 0 && key(o) === key(offer))
}

export function useAIImport(state: AllOffersState) {
  const {
    queryClient,
    sortedProviders,
    filterProvider,
    filterOfferType,
    editedOffers,
    showAIMode, setShowAIMode,
    aiJsonInput, setAiJsonInput,
    aiImportResult, setAiImportResult,
    setEditedOffers,
    setUnchangedOfferIds,
    setNewPowersData,
    setNewGroups,
    setDeprecatedOffers,
    skipFilterResetRef,
    setFilterOfferType,
    openRecapModal,
  } = state

  // Clôtures (id -> valid_to) posées par le dernier import : elles suivent ses nouvelles puissances
  const autoClosuresRef = useRef<Record<string, string>>({})
  // Prix et débuts posés par les imports : retirés si un import suivant redonne la valeur de la base
  const importedEditsRef = useRef<EditedOffersMap>({})

  // Cherche les offres actives du fournisseur par type, avec fallback synonymes
  const findOffersByType = (
    offerType: string,
    allOffers: EnergyOffer[]
  ): { offers: EnergyOffer[]; resolvedType: string } => {
    const direct = allOffers.filter(o => o.provider_id === filterProvider && o.offer_type === offerType && o.is_active !== false)
    if (direct.length > 0) return { offers: direct, resolvedType: offerType }
    for (const synonym of (TYPE_SYNONYMS[offerType] || [])) {
      const synOffers = allOffers.filter(o => o.provider_id === filterProvider && o.offer_type === synonym && o.is_active !== false)
      if (synOffers.length > 0) return { offers: synOffers, resolvedType: synonym }
    }
    return { offers: [], resolvedType: offerType }
  }

  // Déduplication des offres du JSON (individuelles vs groupées)
  const deduplicateOffers = (offers: AIJsonOffer[]): AIJsonOffer[] => {
    const groups = new Map<string, AIJsonOffer[]>()
    for (const offer of offers) {
      const cleanName = (offer.offer_name || '')
        .replace(/\s*-?\s*\d+\s*kVA/gi, '')
        .replace(/\s*-?\s*(BASE|HC[_\s]?HP|TEMPO|EJP)/gi, '')
        .replace(/\s*-\s*-\s*/g, ' - ')
        .replace(/\s+/g, ' ')
        .replace(/\s*-\s*$/, '')
        .trim()
        .toLowerCase() || (offer.offer_name || '').toLowerCase()
      const key = `${offer.offer_type}##${cleanName}`
      if (!groups.has(key)) groups.set(key, [])
      groups.get(key)!.push(offer)
    }
    const result: AIJsonOffer[] = []
    for (const [, offersInGroup] of groups) {
      if (offersInGroup.length === 1) {
        result.push(offersInGroup[0])
        continue
      }
      const multiVariant = offersInGroup.filter((o: AIJsonOffer) => (o.power_variants?.length || 0) > 1)
      const singleVariant = offersInGroup.filter((o: AIJsonOffer) => (o.power_variants?.length || 0) <= 1)
      result.push(...multiVariant)
      for (const sv of singleVariant) {
        const power = sv.power_variants?.[0]?.power_kva
        const isCovered = !!power && multiVariant.some((mv: AIJsonOffer) =>
          isSamePeriod(mv, sv) && mv.power_variants.some((v: AIJsonOffer) => v.power_kva === power)
        )
        if (!isCovered) result.push(sv)
      }
    }
    return result
  }

  // Validation complète du JSON importé
  const validateJsonStructure = (data: Record<string, unknown>): string[] => {
    const errors: string[] = []
    const currentProvider = sortedProviders.find(p => p.id === filterProvider)
    const expectedProviderName = currentProvider?.name || ''

    if (!data.provider_name) {
      errors.push(`Champ "provider_name" manquant. Attendu : "${expectedProviderName}"`)
    } else {
      const jsonProvider = String(data.provider_name).trim().toLowerCase()
      const expected = expectedProviderName.trim().toLowerCase()
      if (jsonProvider !== expected) {
        errors.push(`Fournisseur "${data.provider_name}" ≠ fournisseur sélectionné "${expectedProviderName}"`)
      }
    }

    const unknownRootKeys = Object.keys(data).filter(k => !VALID_ROOT_KEYS.includes(k))
    if (unknownRootKeys.length > 0) {
      errors.push(`Clé(s) inconnue(s) à la racine : ${unknownRootKeys.join(', ')}`)
    }

    const offers = data.offers as AIJsonOffer[]
    for (let i = 0; i < offers.length; i++) {
      const offer = offers[i]
      const offerLabel = `Offre #${i + 1}${offer?.offer_name ? ` (${offer.offer_name})` : ''}`
      if (typeof offer !== 'object' || offer === null) {
        errors.push(`${offerLabel} : n'est pas un objet valide`)
        continue
      }
      if (!offer.offer_name || typeof offer.offer_name !== 'string') {
        errors.push(`${offerLabel} : "offer_name" manquant`)
      }
      if (!offer.offer_type || typeof offer.offer_type !== 'string') {
        errors.push(`${offerLabel} : "offer_type" manquant`)
      }
      if (offer.deprecated !== true && (!offer.power_variants || !Array.isArray(offer.power_variants))) {
        errors.push(`${offerLabel} : "power_variants" manquant ou invalide`)
      }
      // Une date illisible passerait pour absente, et la grille partirait à la date du jour
      for (const key of ['valid_from', 'valid_until']) {
        const date = offer[key]
        // Une heure sans fuseau laisse un doute d'un jour : l'API la lirait en UTC
        if (date && (typeof date !== 'string' || !parisDay(date) || !CERTAIN_DAY.test(date.trim()))) {
          errors.push(`${offerLabel} : "${key}" illisible (${date}), format attendu : AAAA-MM-JJ`)
        }
      }
      // Sans début, une grille close partirait à la date du jour, donc après sa fin
      const [from, until] = [offer.valid_from, offer.valid_until].map(d => typeof d === 'string' ? parisDay(d) : '')
      if (until && offer.power_variants?.length > 0 && (!offer.valid_from || (from && from > until))) {
        errors.push(`${offerLabel} : "valid_from" doit précéder "valid_until" (${offer.valid_from || 'absent'}, ${offer.valid_until})`)
      }
      const unknownOfferKeys = Object.keys(offer).filter(k => !VALID_OFFER_KEYS.includes(k))
      if (unknownOfferKeys.length > 0) {
        errors.push(`${offerLabel} : clé(s) inconnue(s) : ${unknownOfferKeys.join(', ')}`)
      }
      if (offer.power_variants && Array.isArray(offer.power_variants)) {
        for (let j = 0; j < offer.power_variants.length; j++) {
          const v = offer.power_variants[j]
          const variantLabel = `${offerLabel}, variante #${j + 1}`
          if (!v.power_kva || typeof v.power_kva !== 'number') {
            errors.push(`${variantLabel} : "power_kva" manquant ou invalide`)
          }
          if (v.subscription_price === undefined || typeof v.subscription_price !== 'number') {
            errors.push(`${variantLabel} : "subscription_price" manquant ou invalide`)
          }
          const unknownKeys = Object.keys(v).filter(k => !ALL_VALID_VARIANT_KEYS.includes(k))
          if (unknownKeys.length > 0) {
            errors.push(`${variantLabel} : clé(s) inconnue(s) : ${unknownKeys.join(', ')}`)
          }
        }
      }
    }
    return errors
  }

  // Traitement d'une offre deprecated sans données de prix
  const processDeprecatedWithoutPrices = (
    offer: AIJsonOffer,
    allOffers: EnergyOffer[],
    newDeprecated: typeof state.deprecatedOffers extends (infer T)[] ? T[] : never,
    details: AIImportDetail[]
  ) => {
    const matchingOffers = allOffers.filter(o =>
      o.provider_id === filterProvider && o.offer_type === offer.offer_type
    )
    const byName = matchingOffers.filter(o =>
      getCleanOfferName(o.name).toLowerCase().includes(offer.offer_name?.toLowerCase() || '')
    )
    const targetOffers = byName.length > 0 ? byName : matchingOffers
    if (targetOffers.length > 0) {
      newDeprecated.push({
        offer_type: offer.offer_type || '???',
        offer_name: offer.offer_name || '???',
        offer_ids: targetOffers.map(o => o.id),
        warning: offer.warning || 'Offre signalée comme supprimée ou remplacée.',
      })
    }
    details.push({
      offer_type: offer.offer_type || '???',
      offer_name: offer.offer_name || '???',
      matched: 0,
      added: 0,
      deprecated: targetOffers.length > 0 || undefined,
      warning: offer.warning || 'Offre signalée comme supprimée ou remplacée.',
    })
  }

  // Import principal
  const importAIJson = async () => {
    try {
      // Rafraîchir les offres depuis le serveur avant comparaison
      // (évite les faux "Déjà en base" si des offres ont été supprimées ailleurs)
      const currentOffers = await queryClient.fetchQuery({
        ...offersWithHistoryQueryOptions(),
        staleTime: 0,
      })

      // Nettoyer le JSON
      let cleaned = aiJsonInput.trim()
      const codeBlockMatch = cleaned.match(/```(?:json)?\s*([\s\S]*?)```/)
      if (codeBlockMatch) cleaned = codeBlockMatch[1].trim()
      const data = JSON.parse(cleaned)

      // Valider la structure de base
      if (!data.offers || !Array.isArray(data.offers) || data.offers.length === 0) {
        setAiImportResult({ success: false, message: 'Le JSON doit contenir un tableau "offers" non vide.' })
        return
      }

      // Validation complète
      const validationErrors = validateJsonStructure(data)
      if (validationErrors.length > 0) {
        setAiImportResult({
          success: false,
          message: `Validation échouée (${validationErrors.length} erreur${validationErrors.length > 1 ? 's' : ''}) :\n${validationErrors.slice(0, 15).join('\n')}${validationErrors.length > 15 ? `\n... et ${validationErrors.length - 15} autre(s)` : ''}`,
        })
        return
      }

      const details: AIImportDetail[] = []
      // Les nouvelles puissances de l'import précédent sont remplacées par celles-ci : leurs clôtures
      // automatiques aussi, sinon l'ancienne grille se clôt sans remplaçante. Une date modifiée à la main
      // depuis reste.
      const updatedOffers = removeClosures(editedOffers, autoClosuresRef.current)
      const autoClosures: Record<string, string> = {}
      // Offres closes dont la nouvelle grille est déjà en base : leur clôture vaut sans les puissances ajoutées
      const alreadyReplaced = new Set<string>()
      const importedEdits = { ...importedEditsRef.current }
      const addedPowers: Array<{ data: NewPowerData; replaces: EnergyOffer[] }> = []
      const newDeprecated: Array<{ offer_type: string; offer_name: string; offer_ids: string[]; warning: string }> = []
      const historicalGroups: Array<{ name: string; validFrom: string; validTo: string; offer_type: string; alreadyInDb?: boolean; powers: Array<{ power: number; fields: Record<string, string> }> }> = []
      const unchangedIds = new Set<string>()

      // Déduplication des offres du JSON
      const deduplicatedOffers = deduplicateOffers(data.offers)
      const fileNames = deduplicatedOffers.map(o => String(o.offer_name))

      for (const offer of deduplicatedOffers) {
        // En jours de Paris dès l'entrée : un ancien export du site porte des instants UTC
        offer.valid_from = parisDay(offer.valid_from) || undefined
        offer.valid_until = parisDay(offer.valid_until) || undefined

        let isHistoricalImport = false
        let periodWarning: string | undefined
        // Grille ouverte remplacee : close seulement si la nouvelle grille est retenue
        let gridToClose: EnergyOffer[] = []

        // Offre deprecated
        if (offer.deprecated === true) {
          if (offer.power_variants && Array.isArray(offer.power_variants) && offer.power_variants.length > 0) {
            isHistoricalImport = true
          } else {
            processDeprecatedWithoutPrices(offer, currentOffers, newDeprecated, details)
            continue
          }
        } else if (offer.valid_until) {
          // Une grille datée d'une fin s'ajoute à l'historique, elle ne met pas à jour la grille ouverte
          isHistoricalImport = true
        }

        // Valider le type
        if (!offer.offer_type || !KNOWN_TYPES.includes(offer.offer_type)) {
          details.push({
            offer_type: offer.offer_type || '???',
            offer_name: offer.offer_name || '???',
            matched: 0, added: 0,
            warning: `Type d'offre inconnu : "${offer.offer_type}". Types valides : ${SUPPORTED_TYPES.join(', ')}`,
          })
          continue
        }

        // Conversion des types non standard
        const convertedType = UNSUPPORTED_TYPE_CONVERSIONS[offer.offer_type]
        if (convertedType) offer.offer_type = convertedType

        // Valider les variantes
        if (!offer.power_variants || !Array.isArray(offer.power_variants) || offer.power_variants.length === 0) {
          details.push({ offer_type: offer.offer_type, offer_name: offer.offer_name || '???', matched: 0, added: 0, warning: 'Aucune variante de puissance fournie.' })
          continue
        }

        // Dédupliquer les variantes par puissance
        const variantsByPower = new Map<number, typeof offer.power_variants[0]>()
        for (const variant of offer.power_variants) {
          if (!variant.power_kva) continue
          const existing = variantsByPower.get(variant.power_kva)
          if (!existing || (variant.subscription_price || 0) > (existing.subscription_price || 0)) {
            variantsByPower.set(variant.power_kva, variant)
          }
        }
        offer.power_variants = Array.from(variantsByPower.values())

        // Chercher les offres existantes pour ce type
        const { offers: existingForType } = findOffersByType(offer.offer_type, currentOffers)

        // Affiner par nom de groupe
        let existingFiltered = existingForType
        if (isHistoricalImport) {
          existingFiltered = []
        } else if (offer.offer_name && existingForType.length > 0) {
          existingFiltered = findOffersByName(existingForType, offer.offer_name, fileNames)

          // Filtrer par periode pour matcher la bonne offre
          if (existingFiltered.length > 0) {
            if (offer.valid_from) {
              // Import avec valid_from : chercher les offres avec le meme valid_from, en jour
              // de Paris comme findOpenGridToClose et findLaterOpenGrid (avant / meme jour / apres)
              const periodMatch = existingFiltered.filter(o =>
                !o.valid_to && parisDay(o.valid_from) === offer.valid_from
              )
              // La grille importee remplace les grilles ouvertes du meme nom qui debutent avant elle,
              // closes a la veille dans la meme contribution (issue #145). Aussi quand une grille a
              // la meme date existe deja : ses puissances se mettent a jour, les autres s'ajoutent
              gridToClose = findOpenGridToClose(existingForType, offer.offer_name, offer.valid_from)
              // Une grille ouverte qui debute APRES ne se clot pas : doublon, et message qui la cite
              const laterGrid = findLaterOpenGrid(existingForType, offer.offer_name, offer.valid_from)
              if (laterGrid?.valid_from) {
                periodWarning = `Une grille ouverte depuis le ${formatParisDay(laterGrid.valid_from)} existe déjà pour « ${offer.offer_name} » : si elle est en vigueur depuis le ${formatParisDay(offer.valid_from)}, corrigez d'abord sa date de début ; une grille plus ancienne s'importe comme historique (avec "valid_until").`
              }
              existingFiltered = periodMatch.length > 0 ? periodMatch : []
            } else {
              // Import sans valid_from : preferer les offres sans valid_from
              const noFromMatch = existingFiltered.filter(o => !o.valid_from && !o.valid_to)
              if (noFromMatch.length > 0) existingFiltered = noFromMatch
            }
          }
        }

        let matched = 0
        let added = 0
        let unchanged = 0
        const fieldKeys = getFieldKeysForOfferType(offer.offer_type)

        // Vérifier les champs de prix sur la première variante
        if (offer.power_variants.length > 0) {
          const sampleVariant = offer.power_variants[0]
          const allPriceFields = ['base_price', 'base_price_weekend', 'hc_price', 'hp_price', 'hc_price_weekend', 'hp_price_weekend', 'hc_price_summer', 'hp_price_summer', 'hc_price_winter', 'hp_price_winter', 'tempo_blue_hc', 'tempo_blue_hp', 'tempo_white_hc', 'tempo_white_hp', 'tempo_red_hc', 'tempo_red_hp', 'ejp_normal', 'ejp_peak']
          const missingFields = fieldKeys.filter(k => sampleVariant[k] === undefined || sampleVariant[k] === null)
          const unexpectedFields = allPriceFields.filter(k => !fieldKeys.includes(k) && sampleVariant[k] !== undefined && sampleVariant[k] !== null)
          if (missingFields.length > 0 || unexpectedFields.length > 0) {
            const warnings: string[] = []
            if (missingFields.length > 0) warnings.push(`Champs manquants pour ${offer.offer_type} : ${missingFields.join(', ')}`)
            if (unexpectedFields.length > 0) warnings.push(`Champs inattendus pour ${offer.offer_type} : ${unexpectedFields.join(', ')} (attendus : ${fieldKeys.join(', ')})`)
            details.push({ offer_type: offer.offer_type, offer_name: offer.offer_name || offer.offer_type, matched: 0, added: 0, warning: warnings.join('. ') })
            continue
          }
        }

        // Import historique : vérifier si l'offre existe déjà en BDD
        if (isHistoricalImport) {
          const allExistingForType = currentOffers.filter(o =>
            o.provider_id === filterProvider && o.offer_type === offer.offer_type
          )
          const matchingExisting = findOffersByName(allExistingForType, offer.offer_name, fileNames)

          let allUnchanged = true

          for (const variant of offer.power_variants) {
            if (!variant.power_kva || !variant.subscription_price) continue
            const existingMatch = matchingExisting.find(o => {
              if ((o.power_kva || 0) !== variant.power_kva) return false
              return parisDay(o.valid_from) === (offer.valid_from ?? '') && parisDay(o.valid_to) === (offer.valid_until ?? '')
            })
            if (!existingMatch) { allUnchanged = false; break }
            const allFieldsToCheck = ['subscription_price', ...fieldKeys]
            for (const key of allFieldsToCheck) {
              const origVal = Number((existingMatch as unknown as Record<string, unknown>)[key])
              const newVal = key === 'subscription_price' ? Number(variant.subscription_price) : Number(variant[key])
              if (!isNaN(origVal) && !isNaN(newVal) && Math.abs(origVal - newVal) > 0.00001) {
                allUnchanged = false; break
              }
            }
            if (!allUnchanged) break
          }

          if (allUnchanged) {
            const groupPowers: Array<{ power: number; fields: Record<string, string> }> = []
            for (const variant of offer.power_variants) {
              if (!variant.power_kva || !variant.subscription_price) continue
              const fields: Record<string, string> = { subscription_price: String(variant.subscription_price) }
              for (const key of fieldKeys) {
                if (variant[key] !== undefined) fields[key] = String(variant[key])
              }
              groupPowers.push({ power: variant.power_kva, fields })
              unchanged++
            }
            if (groupPowers.length > 0) {
              historicalGroups.push({
                name: offer.offer_name || offer.offer_type,
                validFrom: offer.valid_from || '',
                validTo: offer.valid_until || '',
                offer_type: offer.offer_type,
                alreadyInDb: true,
                powers: groupPowers,
              })
            }
          } else if (!offer.valid_until && hasOpenGrid(deduplicatedOffers, offer)) {
            // Seule, une offre fermée à la vente reste en vigueur sans date de fin. À côté de la grille qui la
            // remplace, elle partirait comme une seconde grille en vigueur
            periodWarning = `Grille obsolète « ${offer.offer_name || offer.offer_type} » écartée : le fichier porte aussi la grille en vigueur, il lui faut une date de fin ("valid_until").`
            toast.warning(periodWarning)
          } else {
            const groupPowers: Array<{ power: number; fields: Record<string, string> }> = []
            for (const variant of offer.power_variants) {
              if (!variant.power_kva || !variant.subscription_price) continue
              const fields: Record<string, string> = { subscription_price: String(variant.subscription_price) }
              for (const key of fieldKeys) {
                if (variant[key] !== undefined) fields[key] = String(variant[key])
              }
              groupPowers.push({ power: variant.power_kva, fields })
              added++
            }
            if (groupPowers.length > 0) {
              historicalGroups.push({
                name: offer.offer_name || offer.offer_type,
                validFrom: offer.valid_from || '',
                validTo: offer.valid_until || '',
                offer_type: offer.offer_type,
                powers: groupPowers,
              })
            }
          }
        } else {
          // Traitement normal : matching ou ajout
          for (const variant of offer.power_variants) {
            if (!variant.power_kva || !variant.subscription_price) continue
            const candidatesByPower = existingFiltered.filter(o => (o.power_kva || 0) === variant.power_kva)
            // Meme critere que l'export : subscription_price DESC, ID DESC
            // Parmi les actives, trier par subscription_price DESC (meme critere que l'export)
            const activeCandidates = candidatesByPower
              .filter(o => !o.valid_to)
              .sort((a, b) => (b.subscription_price || 0) - (a.subscription_price || 0))
            let existing = activeCandidates[0]
            // Dernier recours : offre la plus recente (valid_from) meme expiree
            if (!existing && candidatesByPower.length > 0) {
              existing = [...candidatesByPower].sort((a, b) => {
                const dateA = a.valid_from ? new Date(a.valid_from).getTime() : 0
                const dateB = b.valid_from ? new Date(b.valid_from).getTime() : 0
                return dateB - dateA
              })[0]
            }

            if (existing) {
              const allFieldsToCheck = ['subscription_price', ...fieldKeys]
              let hasRealChange = false
              for (const key of allFieldsToCheck) {
                const origVal = Number((existing as unknown as Record<string, unknown>)[key])
                const newVal = key === 'subscription_price' ? Number(variant.subscription_price) : Number(variant[key])
                if (!isNaN(origVal) && !isNaN(newVal) && Math.abs(origVal - newVal) > 0.00001) { hasRealChange = true; break }
                if (isNaN(origVal) !== isNaN(newVal)) { hasRealChange = true; break }
              }
              if (offer.valid_from && existing.valid_from && parisDay(existing.valid_from) !== offer.valid_from) {
                hasRealChange = true
              }
              if (hasRealChange) {
                const imported: Record<string, string> = { subscription_price: String(variant.subscription_price) }
                for (const key of fieldKeys) {
                  if (variant[key] !== undefined) imported[key] = String(variant[key])
                }
                if (offer.valid_from) imported.valid_from = offer.valid_from
                updatedOffers[existing.id] = { ...updatedOffers[existing.id], ...imported }
                importedEdits[existing.id] = imported
                matched++
              } else {
                // Les valeurs d'un import précédent partent, une correction faite à la main depuis reste
                const imported = importedEdits[existing.id] ?? {}
                const rest = Object.fromEntries(
                  Object.entries(updatedOffers[existing.id] ?? {}).filter(([key, value]) => imported[key] !== value)
                )
                if (Object.keys(rest).length > 0) updatedOffers[existing.id] = rest
                else delete updatedOffers[existing.id]
                delete importedEdits[existing.id]
                unchangedIds.add(existing.id)
                unchanged++
              }
            } else {
              const fields: Record<string, string> = { subscription_price: String(variant.subscription_price) }
              for (const key of fieldKeys) {
                if (variant[key] !== undefined) fields[key] = String(variant[key])
              }
              addedPowers.push({
                data: {
                  power: variant.power_kva,
                  fields,
                  offer_type: offer.offer_type,
                  offer_name: offer.offer_name || offer.offer_type,
                  valid_from: offer.valid_from,
                },
                replaces: gridToClose,
              })
              added++
            }
          }
        }

        // Grille retenue (prix valides, au moins une puissance) : clore celle qu'elle remplace
        if (added + matched + unchanged > 0 && offer.valid_from) {
          const closeDate = dayBefore(offer.valid_from)
          for (const o of gridToClose) {
            // Deux débuts dans le fichier pour la même offre : le plus ancien fixe la clôture, et lui seul y est lié
            if (autoClosures[o.id] < closeDate) continue
            if (autoClosures[o.id] !== closeDate) alreadyReplaced.delete(o.id)
            updatedOffers[o.id] = { ...(updatedOffers[o.id] || {}), valid_to: closeDate }
            autoClosures[o.id] = closeDate
            if (matched + unchanged > 0) alreadyReplaced.add(o.id)
          }
        }

        details.push({
          offer_type: offer.offer_type,
          offer_name: offer.offer_name || offer.offer_type,
          matched, added, unchanged,
          historical: isHistoricalImport || undefined,
          warning: [offer.warning, periodWarning].filter(Boolean).join(' ') || undefined,
        })
      }

      // Appliquer les modifications
      autoClosuresRef.current = autoClosures
      importedEditsRef.current = importedEdits
      setEditedOffers(updatedOffers)
      setUnchangedOfferIds(unchangedIds)
      // Lien posé après la boucle : une grille peut être répartie sur plusieurs entrées du fichier
      setNewPowersData(addedPowers.map(({ data, replaces }) => {
        const closeDate = data.valid_from && dayBefore(data.valid_from)
        const linked = replaces.filter(o => !alreadyReplaced.has(o.id) && autoClosures[o.id] === closeDate)
        if (linked.length === 0) return data
        return { ...data, closures: Object.fromEntries(linked.map(o => [o.id, autoClosures[o.id]])) }
      }))
      setNewGroups(historicalGroups)
      setDeprecatedOffers(newDeprecated)

      // Si multi-types, passer en mode "all"
      const importedTypes = details.map(d => d.offer_type)
      const hasMultipleTypes = new Set(importedTypes).size > 1
      if (hasMultipleTypes && filterOfferType !== 'all') {
        skipFilterResetRef.current = true
        setFilterOfferType('all')
      }

      const totalMatched = details.reduce((sum, d) => sum + d.matched, 0)
      const totalAdded = details.reduce((sum, d) => sum + d.added, 0)
      const totalUnchanged = details.reduce((sum, d) => sum + (d.unchanged || 0), 0)
      const totalDeprecated = newDeprecated.reduce((sum, d) => sum + d.offer_ids.length, 0)

      const parts: string[] = []
      if (totalMatched > 0) parts.push(`${totalMatched} mise(s) à jour`)
      if (totalUnchanged > 0) parts.push(`${totalUnchanged} inchangée(s)`)
      if (totalAdded > 0) parts.push(`${totalAdded} nouvelle(s) puissance(s)`)
      if (totalDeprecated > 0) parts.push(`${totalDeprecated} offre(s) à supprimer`)

      const summary = parts.length > 0 ? parts.join(', ') : 'aucune modification'
      setAiImportResult({ success: true, message: `${details.length} offre(s) importée(s) : ${summary}.`, details })

      const hasChanges = totalMatched > 0 || totalAdded > 0 || totalDeprecated > 0 || historicalGroups.length > 0
      if (hasChanges) {
        toast.success(`Import IA réussi : ${summary}`)
        setShowAIMode(false)
        openRecapModal()
      } else {
        toast.info(`Import IA : ${summary}`)
      }
    } catch (e) {
      setAiImportResult({
        success: false,
        message: `Erreur de parsing JSON : ${e instanceof Error ? e.message : 'format invalide'}`,
      })
      toast.error('Erreur lors du parsing du JSON')
    }
  }

  return {
    showAIMode, setShowAIMode,
    aiJsonInput, setAiJsonInput,
    aiImportResult, setAiImportResult,
    importAIJson,
  }
}
