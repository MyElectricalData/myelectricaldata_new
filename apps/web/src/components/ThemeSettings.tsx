import { Palette } from 'lucide-react'
import { useThemeStore, type ThemeMode } from '@/stores/themeStore'

const options: { mode: ThemeMode; icon: string; label: string }[] = [
  { mode: 'light', icon: '☀️', label: 'Clair' },
  { mode: 'dark', icon: '🌙', label: 'Sombre' },
  { mode: 'system', icon: '💻', label: 'Système' },
]

/** Carte de choix du thème, affichée dans Mon compte (serveur) et Préférences (client). */
export default function ThemeSettings() {
  const { mode, setMode } = useThemeStore()

  return (
    <div className="card">
      <div className="flex items-center gap-2 mb-4">
        <Palette className="text-primary-600 dark:text-primary-400" size={24} />
        <h2 className="text-xl font-semibold">Thème</h2>
      </div>
      <div className="space-y-3">
        <p className="text-sm text-gray-600 dark:text-gray-400">
          Choisissez l'apparence de l'interface
        </p>
        <div className="grid grid-cols-3 gap-3">
          {options.map((option) => (
            <button
              key={option.mode}
              type="button"
              onClick={() => setMode(option.mode)}
              aria-pressed={mode === option.mode}
              className={`p-4 rounded-lg border-2 transition-colors ${
                mode === option.mode
                  ? 'border-primary-500 bg-primary-50 dark:bg-primary-900/20'
                  : 'border-gray-200 dark:border-gray-700 hover:border-primary-300 dark:hover:border-primary-700'
              }`}
            >
              <div className="text-center">
                <div className="text-2xl mb-2" aria-hidden="true">{option.icon}</div>
                <div className="text-sm font-medium">{option.label}</div>
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
