import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import DonationModal from '../DonationModal'

describe('Soutenez le projet', () => {
  beforeEach(() => {
    render(<DonationModal isOpen onClose={vi.fn()} />)
  })

  it('ouvre le lien PayPal.me dans un nouvel onglet', () => {
    const lien = screen.getByRole('link', { name: /PayPal/i })
    expect(lien).toHaveAttribute('target', '_blank')
    expect(lien).toHaveAttribute('rel', 'noopener noreferrer')
    expect(lien).toHaveAttribute('href', 'https://paypal.me/m4dm4rtig4n')
  })

  it('ne propose aucun lien vers paypal.com/donate', () => {
    for (const lien of screen.getAllByRole('link')) {
      expect(lien.getAttribute('href')).not.toContain('paypal.com/donate')
    }
  })

  it('conserve le lien Buy Me a Coffee', () => {
    const lien = screen.getByRole('link', { name: /Buy Me a Coffee/i })
    expect(lien).toHaveAttribute('href', 'https://buymeacoffee.com/m4dm4rtig4n')
  })

  it('conserve le fichier du QR code PayPal', () => {
    expect(screen.getByAltText('QR PayPal')).toHaveAttribute('src', '/paypal.png')
  })

  // Empreinte du PNG décodé à la main : il mène à https://paypal.me/m4dm4rtig4n.
  // Changer l'image impose de la redécoder avant de mettre l'empreinte à jour.
  it('sert le QR code PayPal vérifié', async () => {
    // @ts-expect-error pas de @types/node dans ce paquet, Vitest tourne pourtant sous Node
    const { readFileSync } = await import('node:fs')
    const octets = new Uint8Array(readFileSync('public/paypal.png'))
    const empreinte = new Uint8Array(await crypto.subtle.digest('SHA-256', octets))
    expect(Array.from(empreinte, (o) => o.toString(16).padStart(2, '0')).join('')).toBe(
      '95299f11066573ba39cd195f4f8ffe83ca651ce87810d24cc7d02a9562f7b4cb'
    )
  })
})
