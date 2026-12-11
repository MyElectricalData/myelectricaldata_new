import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'

// MED-210 : ajout administratif d'un PDL, refus métier (HTTP 200, success=false) et contournement du contrôle

const { pdlApi, adminApi, toast, auth } = vi.hoisted(() => ({
  pdlApi: { adminAddPdl: vi.fn(), create: vi.fn() },
  adminApi: { listUsers: vi.fn() },
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  auth: { user: { id: 'admin-1', email: 'admin@example.org', is_admin: true } },
}))
vi.mock('@/api/pdl', () => ({ pdlApi }))
vi.mock('@/api/admin', () => ({ adminApi }))
vi.mock('@/stores/notificationStore', () => ({ toast }))
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: auth.user }) }))

import AddPDL from '@/pages/Admin/AddPDL'

const PRM = '12345678901234'

const refus = (code: string, message = 'message du serveur') => ({ success: false, error: { code, message } })

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  )
  return render(<AddPDL />, { wrapper })
}

// Choisit le compte cible dans la liste déroulante, saisit le PRM, décoche « Vérifier l'unicité »
const fillForm = async (email: string) => {
  const search = screen.getByPlaceholderText(/Tapez pour rechercher/)
  fireEvent.change(search, { target: { value: email } })
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(email) }))
  fireEvent.change(screen.getByPlaceholderText('00000000000000'), { target: { value: PRM } })
  fireEvent.click(screen.getByLabelText(/Vérifier l'unicité/))
}

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Ajouter le PDL' }))

beforeEach(() => {
  vi.clearAllMocks()
  auth.user = { id: 'admin-1', email: 'admin@example.org', is_admin: true }
  adminApi.listUsers.mockResolvedValue({
    success: true,
    data: {
      users: [
        { id: 'user-2', email: 'titulaire@example.org', client_id: 'abc', is_admin: false },
        { id: 'admin-1', email: 'admin@example.org', client_id: 'adm', is_admin: true },
      ],
    },
  })
})

describe('AddPDL (admin) : refus métier de POST /pdl/admin/add', () => {
  it.each([
    ['CONSENT_NOT_FOUND', /aucun consentement pour ce PDL/],
    ['ENEDIS_UNAVAILABLE', /n'a pas pu vérifier le consentement/],
    ['ENEDIS_API_NOT_SUBSCRIBED', /API non souscrite/],
    ['PDL_LINKED_ELSEWHERE', /déjà rattaché à un autre compte/],
    ['PDL_EXISTS', /déjà rattaché à ce compte/],
    ['USER_NOT_FOUND', /Utilisateur introuvable/],
  ])('%s : message dédié, jamais « ajouté avec succès »', async (code, texte) => {
    pdlApi.adminAddPdl.mockResolvedValue(refus(code))
    renderPage()
    await fillForm('titulaire@example.org')
    submit()

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error.mock.calls[0][0]).toMatch(texte)
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('code inconnu : repli sur le message du serveur', async () => {
    pdlApi.adminAddPdl.mockResolvedValue(refus('AUTRE_CODE', 'texte du serveur'))
    renderPage()
    await fillForm('titulaire@example.org')
    submit()

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('texte du serveur'))
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('erreur HTTP (axios) : le code de error.response.data est lu', async () => {
    pdlApi.adminAddPdl.mockRejectedValue({ response: { data: { error: { code: 'CONSENT_NOT_FOUND', message: 'x' } } } })
    renderPage()
    await fillForm('titulaire@example.org')
    submit()

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(toast.error.mock.calls[0][0]).toMatch(/aucun consentement pour ce PDL/)
  })

  it('succès : toast de succès, pas de toast d\'erreur', async () => {
    pdlApi.adminAddPdl.mockResolvedValue({ success: true, data: { id: 'p1' } })
    renderPage()
    await fillForm('titulaire@example.org')
    submit()

    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1))
    expect(toast.success.mock.calls[0][0]).toContain(PRM)
    expect(toast.error).not.toHaveBeenCalled()
  })
})

describe('AddPDL (admin) : case « Ne pas vérifier le consentement »', () => {
  it('décochée par défaut : skip_consent_check vaut false dans la requête', async () => {
    pdlApi.adminAddPdl.mockResolvedValue({ success: true, data: {} })
    renderPage()
    await fillForm('titulaire@example.org')
    submit()

    await waitFor(() => expect(pdlApi.adminAddPdl).toHaveBeenCalledTimes(1))
    expect(pdlApi.adminAddPdl.mock.calls[0][0]).toMatchObject({
      user_email: 'titulaire@example.org',
      usage_point_id: PRM,
      skip_consent_check: false,
    })
  })

  it('cochée : skip_consent_check vaut true', async () => {
    pdlApi.adminAddPdl.mockResolvedValue({ success: true, data: {} })
    renderPage()
    await fillForm('titulaire@example.org')
    fireEvent.click(screen.getByLabelText(/Ne pas vérifier le consentement/))
    submit()

    await waitFor(() => expect(pdlApi.adminAddPdl).toHaveBeenCalledTimes(1))
    expect(pdlApi.adminAddPdl.mock.calls[0][0].skip_consent_check).toBe(true)
  })

  it('décochée quand le PRM change (le contournement vaut pour UN PDL)', async () => {
    renderPage()
    await fillForm('titulaire@example.org')
    const caseSkip = screen.getByLabelText(/Ne pas vérifier le consentement/) as HTMLInputElement
    fireEvent.click(caseSkip)
    expect(caseSkip.checked).toBe(true)

    fireEvent.change(screen.getByPlaceholderText('00000000000000'), { target: { value: '99999999999999' } })
    await waitFor(() => expect((screen.getByLabelText(/Ne pas vérifier le consentement/) as HTMLInputElement).checked).toBe(false))
  })

  it('absente sans compte cible, et pour le compte de l\'admin lui-même', async () => {
    renderPage()
    expect(screen.queryByLabelText(/Ne pas vérifier le consentement/)).toBeNull()

    await fillForm('admin@example.org')
    expect(screen.queryByLabelText(/Ne pas vérifier le consentement/)).toBeNull()
  })

  it('compte de l\'admin : refus de POST /pdl affiché aussi (PDL_EXISTS en 200)', async () => {
    pdlApi.create.mockResolvedValue(refus('PDL_EXISTS'))
    renderPage()
    await fillForm('admin@example.org')
    submit()

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(pdlApi.adminAddPdl).not.toHaveBeenCalled()
    expect(toast.success).not.toHaveBeenCalled()
  })
})
