"""Faux client Valkey partagé par les tests MED-164."""

import time


class FauxValkey:
    """Client asynchrone minimal avec expiration réelle et TTL en secondes."""

    def __init__(self):
        self.valeurs = {}
        self.ttls = {}
        self.expirations = {}

    def expirer(self, cle):
        if cle in self.expirations and time.monotonic() >= self.expirations[cle]:
            self.valeurs.pop(cle, None)
            self.ttls.pop(cle, None)
            self.expirations.pop(cle, None)

    async def get(self, cle):
        self.expirer(cle)
        return self.valeurs.get(cle)

    async def set(self, cle, valeur, *, nx=False, ex=None, px=None, get=False):
        self.expirer(cle)
        precedente = self.valeurs.get(cle)
        if nx and cle in self.valeurs:
            return None
        self.valeurs[cle] = valeur if isinstance(valeur, bytes) else str(valeur).encode()
        duree = ex if ex is not None else (px / 1000 if px is not None else None)
        self.ttls.pop(cle, None)
        self.expirations.pop(cle, None)
        if duree is not None:
            self.ttls[cle] = duree
            self.expirations[cle] = time.monotonic() + duree
        return precedente if get else True

    async def setex(self, cle, seconds, valeur):
        return await self.set(cle, valeur, ex=seconds)

    async def delete(self, *cles):
        nombre = 0
        for cle in cles:
            self.expirer(cle)
            if cle in self.valeurs:
                nombre += 1
                del self.valeurs[cle]
            self.ttls.pop(cle, None)
            self.expirations.pop(cle, None)
        return nombre

    async def ttl(self, cle):
        self.expirer(cle)
        if cle not in self.valeurs:
            return -2
        if cle not in self.expirations:
            return -1
        return max(0, round(self.expirations[cle] - time.monotonic()))

