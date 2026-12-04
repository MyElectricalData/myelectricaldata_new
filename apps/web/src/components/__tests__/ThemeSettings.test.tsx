import { beforeEach, describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import ThemeSettings from '../ThemeSettings'
import { useThemeStore } from '@/stores/themeStore'

describe('ThemeSettings', () => {
  beforeEach(() => {
    useThemeStore.setState({ mode: 'system', isDark: false })
    document.documentElement.classList.remove('dark')
  })

  it('affiche les trois modes et indique le mode courant', () => {
    render(<ThemeSettings />)
    expect(screen.getByRole('heading', { name: 'Thème', level: 2 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Clair/ })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: /Sombre/ })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: /Système/ })).toHaveAttribute('aria-pressed', 'true')
  })

  it('applique les modes sombre puis clair au store et au document', () => {
    render(<ThemeSettings />)
    fireEvent.click(screen.getByRole('button', { name: /Sombre/ }))
    expect(useThemeStore.getState().mode).toBe('dark')
    expect(document.documentElement).toHaveClass('dark')
    expect(screen.getByRole('button', { name: /Sombre/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /Système/ })).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(screen.getByRole('button', { name: /Clair/ }))
    expect(useThemeStore.getState().mode).toBe('light')
    expect(document.documentElement).not.toHaveClass('dark')
    expect(screen.getByRole('button', { name: /Clair/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /Sombre/ })).toHaveAttribute('aria-pressed', 'false')
  })
})
