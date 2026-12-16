import { beforeEach, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
const droits = vi.hoisted(() => ({ liste: [] as string[] }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ hasPermission: (r: string) => droits.liste.includes(r) }) }))
import AdminTabs from '@/components/AdminTabs'

const afficher = () => render(<MemoryRouter initialEntries={['/admin/stats']}><AdminTabs /></MemoryRouter>)

beforeEach(() => { droits.liste = [] })

it('MED-249 : onglet Statistiques pour qui a admin_dashboard', () => {
  droits.liste = ['admin_dashboard']
  afficher()
  expect(screen.getByRole('link', { name: 'Statistiques' }).getAttribute('href')).toBe('/admin/stats')
})

it('MED-249 : pas d\'onglet Statistiques sans admin_dashboard (la route répondrait /forbidden)', () => {
  afficher()
  expect(screen.queryByRole('link', { name: 'Statistiques' })).toBeNull()
})
