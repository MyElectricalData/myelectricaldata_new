import type { YearlyCost } from '../types/euro.types'

// Champs Tempo d'une période pour les exports JSON (MED-273) : absents hors Tempo et prix de jour de pointe
export const tempoUncoloredExportFields = (period: YearlyCost) =>
  period.tempoUncoloredDays !== undefined
    ? {
        tempoUncoloredDays: period.tempoUncoloredDays,
        tempoUncoloredFirstDay: period.tempoUncoloredFirstDay,
        tempoUncoloredLastDay: period.tempoUncoloredLastDay
      }
    : {}
