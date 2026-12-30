// Tout ce que la police Helvetica de jsPDF ne sait pas écrire (hors Windows-1252)
const UNPRINTABLE = /[^\t\r\n\x20-\x7e\xa0-\xff€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–\u2014˜™š›œžŸ]/gu

/** Texte libre (nom du compteur, d'une offre, d'un fournisseur) sans émoji ni caractère illisible dans un PDF. */
export function pdfText(text: string): string {
  return text.normalize('NFC').replace(UNPRINTABLE, '').replace(/ {2,}/g, ' ').trim()
}
