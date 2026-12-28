/** MED-288 : la console du navigateur ne reçoit ni mot de passe, ni jeton, ni code OAuth. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { setDebugMode } from '@/utils/logger'
import OAuthCallback from '../OAuthCallback'
import Signup from '../Signup'

const MOT_DE_PASSE = 'K9m2Zx-valide!'
const CAPTCHA = 'C3w9Xt-epreuve-captcha'
const CODE = 'X5b2Rd-code'

const signup = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ signup, signupLoading: false, signupError: null }) }))

const NIVEAUX = ['log', 'debug', 'info', 'warn', 'error'] as const
let console_: string[]

beforeEach(() => {
  console_ = []
  // JSON montre ce que la console laisse déplier : config.data d'une erreur axios compris (toJSON)
  for (const niveau of NIVEAUX) {
    vi.spyOn(console, niveau).mockImplementation((...args) => {
      console_.push(args.map((a) => `${a} ${JSON.stringify(a)}`).join(' '))
    })
  }
  setDebugMode(true)
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
  localStorage.clear()
  delete window.turnstile
  delete window.__OAUTH_REDIRECTING__
})

const afficher = (page: React.ReactNode, url = '/') =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[url]}>{page}</MemoryRouter>
    </QueryClientProvider>
  )

describe('console du navigateur', () => {
  it("n'écrit ni le mot de passe ni le captcha d'une inscription refusée", () => {
    vi.stubEnv('VITE_TURNSTILE_SITE_KEY', 'cle-publique')
    const script = document.createElement('script')
    script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js'
    script.type = 'text/plain'
    document.head.appendChild(script)
    window.turnstile = { render: (_, options) => (options.callback(CAPTCHA), 'widget'), reset: vi.fn() }
    signup.mockImplementation((donnees, { onError }) => {
      const config = { url: 'accounts/signup', data: JSON.stringify(donnees) } as InternalAxiosRequestConfig
      onError(new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', config))
    })

    const { container } = afficher(<Signup />)
    fireEvent.change(container.querySelector('input[type="email"]')!, { target: { value: 'lectrice@example.com' } })
    for (const champ of container.querySelectorAll('input[type="password"]')) {
      fireEvent.change(champ, { target: { value: MOT_DE_PASSE } })
    }
    fireEvent.submit(container.querySelector('form')!)
    script.remove()

    expect(signup.mock.calls[0][0]).toMatchObject({ password: MOT_DE_PASSE, turnstile_token: CAPTCHA })
    const sortie = console_.join('\n')
    expect(sortie).toContain('[SIGNUP] Error')
    expect(sortie).toContain('409')
    expect(sortie).toContain('[TURNSTILE] Token received')
    expect(sortie).not.toContain(MOT_DE_PASSE.slice(0, 6))
    expect(sortie).not.toContain(CAPTCHA.slice(0, 6))
  })

  it("n'écrit pas le code OAuth du retour Enedis", () => {
    window.__OAUTH_REDIRECTING__ = true // pas de navigation réelle dans jsdom
    afficher(<OAuthCallback />, `/oauth/callback?code=${CODE}&usage_point_id=00000000000000`)
    expect(screen.getByText('Traitement du consentement')).toBeInTheDocument()
    const sortie = console_.join('\n')
    expect(sortie).toContain('[OAuthCallback]')
    expect(sortie).not.toContain(CODE.slice(0, 6))
  })
})
