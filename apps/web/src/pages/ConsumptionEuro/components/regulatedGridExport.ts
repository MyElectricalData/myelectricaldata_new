import type { YearlyCost } from '../types/euro.types'

// Jours sans grille réglementée connue d'une période pour les exports JSON (MED-284) : absents hors tarif réglementé
export const regulatedGridExportFields = (period: YearlyCost) =>
  period.unknownGridDays !== undefined
    ? {
        unknownGridDays: period.unknownGridDays,
        unknownGridFirstDay: period.unknownGridFirstDay,
        unknownGridLastDay: period.unknownGridLastDay
      }
    : {}
