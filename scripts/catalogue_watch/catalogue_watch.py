"""Contrôle hebdomadaire des grilles du catalogue.

Compare le catalogue public aux documents et aux pages des fournisseurs, puis rend une ligne par grille à vérifier.
Ne corrige rien, n'écrit aucun prix et ne garde aucun document. Voir README.md.
"""

import argparse
import hashlib
import http.client
import ipaddress
import json
import posixpath
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit

WITHDRAWN, NEW_EDITION, NEW_ADDRESS, NEW_GRID, PRICES_MISSING, MANUAL = (
    "withdrawn",
    "new_edition",
    "new_address",
    "new_grid",
    "prices_missing",
    "manual",
)
# Ordre d'affichage, et priorité quand une même grille a plusieurs signaux
KINDS = (WITHDRAWN, NEW_EDITION, NEW_ADDRESS, NEW_GRID, PRICES_MISSING, MANUAL)
LABELS = {
    WITHDRAWN: "Offre retirée",
    NEW_EDITION: "Nouvelle édition",
    NEW_ADDRESS: "Nouvelle adresse",
    NEW_GRID: "Nouvelle grille",
    PRICES_MISSING: "Prix introuvables",
    MANUAL: "À vérifier",
}
REASONS = {
    "refused": "le site refuse les robots, à lire à la main",
    "dead_link": "lien mort",
    "unreachable": "site injoignable à ce passage",
    "image": "tableau en image, illisible par l'outil",
    "not_pdf": "l'adresse citée ne rend pas un PDF",
    "no_address": "aucune adresse de grille au catalogue",
    "bad_address": "adresse inexploitable au catalogue",
    "hint": "indice tiers inexploitable",
}

API = "https://www.v2.myelectricaldata.fr/api/energy"
USER_AGENT = "Mozilla/5.0 (compatible; catalogue-watch/1.0)"
MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
CATALOGUE_STEP = Decimal("0.00001")  # Précision du catalogue, parfois moindre que celle du document
MIN_WORDS = 40  # Une page de grille en porte des centaines : en dessous, son tableau est une image

KWH_FIELDS = (
    *("base_price", "hc_price", "hp_price", "base_price_weekend", "hc_price_weekend", "hp_price_weekend"),
    *("hc_price_winter", "hp_price_winter", "hc_price_summer", "hp_price_summer", "peak_day_price"),
    *("tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp", "tempo_red_hc", "tempo_red_hp"),
    *("ejp_normal", "ejp_peak"),
)
ENTRY_FIELDS = ("price_updated_at", "created_at", "valid_from")


class CatalogueError(Exception):
    """Le catalogue ou ses fournisseurs sont illisibles."""


@dataclass(frozen=True)
class Response:
    """Réponse HTTP, avec statut absent en cas de panne réseau."""

    status: int | None
    body: bytes = b""
    modified: datetime | None = None
    location: str = ""


@dataclass(frozen=True)
class Signal:
    """Anomalie à vérifier sur une grille ou un document."""

    kind: str
    provider: str
    offer: str
    affected: int
    total: int
    url: str
    deposited: date | None = None
    reason: str = ""


@dataclass(frozen=True)
class Report:
    """Signaux et bilan de lecture du passage."""

    signals: tuple[Signal, ...]
    documents: int
    documents_read: int
    set_aside: int = 0
    hints_updated: date | None = None


@dataclass(frozen=True)
class Document:
    """Nombres d'une grille, en euros ; `problem` dit pourquoi elle n'a pas pu être lue."""

    problem: str = ""
    numbers: frozenset[Decimal] = frozenset()
    has_image: bool = False  # Un tableau au moins est une image : un prix absent ne prouve rien
    modified: datetime | None = None

    @property
    def deposited(self) -> date | None:
        return self.modified.date() if self.modified else None

    def lacks(self, offer: dict, fields: tuple[str, ...]) -> bool:
        """Un des prix de l'offre n'y figure pas"""
        return any(price not in self.numbers for price in prices(offer, fields))

    def deposited_after(self, offers: list[dict]) -> bool:
        return self.modified is not None and self.modified > max(map(entered_at, offers))


# --- Catalogue ---


def _source(origin: str, fetch) -> list[dict]:
    if origin.startswith(("http://", "https://")):
        response = fetch(origin)
        if response.status != 200:
            raise CatalogueError(f"{origin} : statut {response.status}")
        content = response.body
    else:
        try:
            content = Path(origin).read_bytes()
        except OSError as error:
            raise CatalogueError(f"{origin} : {error.strerror}") from error
    try:
        payload = json.loads(content)
    except ValueError as error:
        raise CatalogueError(f"{origin} : JSON illisible") from error
    data = payload.get("data") if isinstance(payload, dict) and payload.get("success") else None
    if not isinstance(data, list) or not data:
        raise CatalogueError(f"{origin} : aucune donnée")
    return data


def load_catalogue(offers: str, providers: str, fetch) -> tuple[list[dict], dict[str, str]]:
    """
    Charge les offres et les noms des fournisseurs depuis des URL ou des fichiers

    Raises:
        CatalogueError: If a source is missing, unreadable, unsuccessful or empty
    """
    return _source(offers, fetch), {p["id"]: p["name"] for p in _source(providers, fetch)}


def _instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def entered_at(offer: dict) -> datetime:
    """Notre dernière saisie : `price_updated_at` peut précéder le début de validité"""
    return max(_instant(offer[field]) for field in ENTRY_FIELDS if offer.get(field))


def in_force(offers: list[dict], now: datetime) -> tuple[list[dict], list[dict]]:
    """Offres en vigueur, puis offres saisies à l'avance"""
    current, coming = [], []
    for offer in offers:
        if offer.get("is_active", True) and not (offer.get("valid_to") and _instant(offer["valid_to"]) <= now):
            later = offer.get("valid_from") and _instant(offer["valid_from"]) > now
            (coming if later else current).append(offer)
    return current, coming


def prices(offer: dict, fields: tuple[str, ...]) -> list[Decimal]:
    # Un prix nul n'est pas un prix : il ne figure dans aucune grille
    return [price for field in fields if offer.get(field) and (price := Decimal(str(offer[field])))]


# --- Lecture ---


def is_web_address(url: str) -> bool:
    """Adresse d'un site public. Le catalogue est nourri par des contributions : pas d'adresse locale ni d'IP nue."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username is not None or "." not in host:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return not re.search(r"[\s\x00-\x1f]", url)
    return False


def _joined(base: str, link: str) -> str:
    """Adresse absolue, vide si le lien est mal formé : une page fautive n'arrête pas le passage"""
    try:
        return urldefrag(urljoin(base, link)).url
    except ValueError:
        return ""


def _place(url: str) -> tuple[str, str]:
    """Hôte et chemin normalisés : un site exclu le reste quelle que soit l'écriture de son adresse"""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".").removeprefix("www.")
    return host, posixpath.normpath("/" + unquote(parts.path).lstrip("/")).casefold()


class Reader:
    """Lit chaque adresse une seule fois, avec une pause, sans jamais insister auprès d'un site qui refuse."""

    def __init__(self, fetch, never_contact: list[dict], pause: float, sleep) -> None:
        self._fetch = fetch
        self._never = [_place(entry["prefix"]) for entry in never_contact]
        self._pause = pause
        self._sleep = sleep
        self._answers: dict[str, Response] = {}
        self._refusing: set[str] = set()
        self._seen: dict[str, tuple[Response, str]] = {}
        self._documents: dict[str, Document] = {}

    def get(self, url: str) -> tuple[Response, str]:
        """Réponse finale et motif d'échec, vide si la page a été lue"""
        if url not in self._seen:
            self._seen[url] = self._follow(url)
        return self._seen[url]

    def _follow(self, url: str) -> tuple[Response, str]:
        # Les redirections passent ici, pas dans http_fetch : un site exclu ne doit pas être atteint par rebond
        for _ in range(MAX_REDIRECTS + 1):
            if not is_web_address(url):
                return Response(None), "bad_address"
            host, path = _place(url)
            excluded = any(host == site and path.startswith(prefix) for site, prefix in self._never)
            if excluded or host in self._refusing:
                return Response(None), "refused"
            if url not in self._answers:
                if self._answers:
                    self._sleep(self._pause)
                self._answers[url] = self._fetch(url)
            response = self._answers[url]
            if response.status == 200:
                return response, ""
            if response.status in (401, 403, 429):
                self._refusing.add(host)
                return response, "refused"
            if response.status in (404, 410):
                return response, "dead_link"
            if response.status not in (301, 302, 303, 307, 308) or not response.location:
                break
            url = _joined(url, response.location)
        return Response(None), "unreachable"

    def document(self, url: str) -> Document:
        if url not in self._documents:
            response, problem = self.get(url)
            self._documents[url] = Document(problem) if problem else parse_document(response)
        return self._documents[url]


def _rounded(number: Decimal) -> Decimal:
    return number.quantize(CATALOGUE_STEP, ROUND_HALF_UP)


def _looks_like_price(number: Decimal) -> bool:
    """Un prix du kWh, en euros ou en centimes : 0,2016 ou 20,16, mais ni 9,84 € de frais ni un article 11.2"""
    euros = number < 1 and number % Decimal("0.01")
    return bool(euros or (10 <= number < 100 and number % Decimal("0.1")))


def parse_document(response: Response) -> Document:
    """Nombres d'un PDF, lu par l'entrée standard : rien n'est écrit sur disque"""
    if not response.body.startswith(b"%PDF"):
        return Document("not_pdf")
    try:
        output = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
            input=response.body,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return Document("not_pdf")
    text = output.decode("utf-8", "replace")
    words = [len(page.split()) for page in text.split("\f")[:-1]]
    if not any(count >= MIN_WORDS for count in words):
        return Document("image")
    # Six chiffres au plus avant la virgule : un numéro de contrat n'est pas un prix
    found = re.findall(r"(?<![\d.,])\d{1,6}(?:[.,]\d+)?(?!\d)", text)
    numbers = {Decimal(number.replace(",", ".")) for number in found}
    return Document(
        # Lus en euros et en centimes, convertis avant l'arrondi
        numbers=frozenset(_rounded(value) for number in numbers for value in (number, number / 100)),
        # La première page peut être une couverture
        has_image=any(count < MIN_WORDS for count in words[1:]) or not any(map(_looks_like_price, numbers)),
        modified=response.modified,
    )


class _Page(HTMLParser):
    """Texte visible et liens d'une page ; un bloc coupe la phrase, une mise en forme non."""

    HIDDEN = frozenset({"script", "style", "template", "noscript"})
    VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})
    INLINE = frozenset({"a", "b", "strong", "i", "em", "u", "span", "small", "sup", "sub", "font", "mark"})

    def __init__(self, content: bytes) -> None:
        super().__init__()
        self._hidden = ""  # Balise masquée en cours, et ses semblables ouvertes à l'intérieur
        self._depth = 0
        self._parts: list[str] = []
        self.links: list[str] = []
        self.feed(content.decode("utf-8", "replace"))
        self.close()
        self.text = "".join(self._parts)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._hidden:
            self._depth += tag == self._hidden
        elif tag in self.HIDDEN or (tag not in self.VOID and self._masked(dict(attrs))):
            self._hidden, self._depth = tag, 1
        self.handle_startendtag(tag, attrs)

    @staticmethod
    def _masked(attrs: dict[str, str | None]) -> bool:
        return "hidden" in attrs or bool(re.search(r"display\s*:\s*none", attrs.get("style") or "", re.IGNORECASE))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a" and (link := dict(attrs).get("href")):
            self.links.append(link)
        if tag not in self.INLINE:
            self._parts.append(" " if tag == "br" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._hidden:
            self._depth -= 1
            if not self._depth:
                self._hidden = ""
        if tag not in self.INLINE:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self._parts.append(re.sub(r"\s+", " ", data))


def plain(text: str) -> str:
    """Sans accents, casse ni apostrophe typographique"""
    decomposed = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def says_withdrawn(text: str, offer: str) -> bool:
    """La page écrit elle-même que CETTE offre n'est plus vendue. Une simple absence ne compte jamais."""
    named = re.findall(
        r"l'offre +((?:(?!l'offre )[^\n]){2,60}?) +n'est +plus +(?:disponible|commercialise|propose|en vente)",
        plain(text),
    )
    return any(re.match(rf"{re.escape(' '.join(name.split()))}\b", plain(offer)) for name in named)


# --- Règles ---


def _file_name(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1]) if is_web_address(url) else ""


class _Watch:
    """Un passage : applique chaque règle et ne garde qu'une ligne par grille."""

    def __init__(self, offers: list[dict], coming: list[dict], providers: dict[str, str], reader: Reader) -> None:
        self.reader = reader
        self.grids: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.by_provider: dict[str, list[dict]] = defaultdict(list)
        self.by_url: dict[str, list[dict]] = defaultdict(list)
        self.key: dict[int, tuple[str, str]] = {}
        for offer in offers:
            provider = providers.get(offer["provider_id"], "Fournisseur inconnu")
            self.key[id(offer)] = (provider, offer["name"])
            self.grids[provider, offer["name"]].append(offer)
            self.by_provider[provider].append(offer)
            if offer.get("offer_url"):
                self.by_url[offer["offer_url"]].append(offer)
        # Grilles saisies à l'avance : ni contrôlées ni comptées, mais déjà connues
        self.coming: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for offer in coming:
            self.coming[providers.get(offer["provider_id"], "Fournisseur inconnu"), offer["name"]].append(offer)
        self.known_urls = self.by_url.keys() | {offer.get("offer_url") for offer in coming}
        self.strong: dict[tuple[str, str], Signal] = {}
        self.others: list[Signal] = []
        self.pending: list[tuple[str, str, list[dict]]] = []  # Documents illisibles : (motif, adresse, offres)
        self.closed_pages: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
        self.linked: set[tuple[str, str]] = set()
        self.set_aside = 0

    def keep(self, signal: Signal) -> None:
        """Garde le signal le plus parlant de la grille ; à nature égale, cumule ses documents"""
        key = (signal.provider, signal.offer)
        known = self.strong.get(key)
        if known and known.kind == signal.kind:
            if signal.kind == NEW_ADDRESS:
                return  # Mêmes offres, déjà comptées
            # Une grille répartie sur plusieurs documents : le premier lien suffit à la retrouver
            affected = known.affected + signal.affected
            signal = Signal(**{**vars(known), "affected": affected})
        elif known and KINDS.index(known.kind) < KINDS.index(signal.kind):
            return
        self.strong[key] = signal

    def outdated(self, document: Document, offers: list[dict], fields: tuple[str, ...]) -> list[dict]:
        """Offres dont un prix manque au document, sauf si leur version à venir, déjà saisie, s'y trouve en entier"""

        def awaited(offer: dict) -> bool:
            return any(
                all(later.get(field) == offer.get(field) for field in ("offer_type", "power_kva"))
                and not document.lacks(later, fields)
                for later in self.coming.get(self.key[id(offer)], [])
            )

        return [offer for offer in offers if document.lacks(offer, fields) and not awaited(offer)]

    def manual(self, provider: str, offer: str, count: int, url: str, reason: str) -> None:
        self.others.append(Signal(MANUAL, provider, offer, count, count, url, reason=reason))

    def cited_documents(self) -> tuple[int, int]:
        """Documents cités et documents lus"""
        read = 0
        for url, offers in sorted(self.by_url.items()):
            document = self.reader.document(url)
            if document.problem:
                self.pending.append((document.problem, url, offers))
                continue
            missing = self.outdated(document, offers, KWH_FIELDS)
            if missing and document.has_image:
                self.pending.append(("image", url, missing))
                continue
            read += 1
            by_grid = defaultdict(list)
            for offer in missing:
                by_grid[self.key[id(offer)]].append(offer)
            for key, touched in by_grid.items():
                kind = NEW_EDITION if document.deposited_after(touched) else PRICES_MISSING
                self.keep(Signal(kind, *key, len(touched), len(self.grids[key]), url, document.deposited))
        return len(self.by_url), read

    def new_links(self, url: str, page: _Page, links: str) -> list[str]:
        """Grilles liées par la page et absentes du catalogue"""
        found = {_joined(url, link) for link in page.links} - self.known_urls
        return sorted(link for link in found if re.search(links, link))

    def offer_page(self, provider: str, offer: str, url: str, links: str | None) -> None:
        offers = self.grids.get((provider, offer))
        if not offers:
            return  # Catalogue corrigé : plus rien à suivre
        response, problem = self.reader.get(url)
        if problem:
            self.closed_pages[provider, url, problem].extend(offers)
            return
        page = _Page(response.body)
        if says_withdrawn(page.text, offer):
            self.keep(Signal(WITHDRAWN, provider, offer, len(offers), len(offers), url))
        elif links:
            for link in self.new_links(url, page, links):
                self.other_address(provider, offer, link)

    def grid_page(self, provider: str, url: str, links: str) -> None:
        offers = self.by_provider.get(provider)
        if not offers:
            return
        response, problem = self.reader.get(url)
        if problem:
            self.manual(provider, "page des grilles", len(offers), url, problem)
            return
        for link in self.new_links(url, _Page(response.body), links):
            self.new_grid(provider, link)

    def new_grid(self, provider: str, url: str) -> None:
        if (provider, url) in self.linked:
            return  # Déjà vue sur une autre page du fournisseur
        self.linked.add((provider, url))
        name = _file_name(url)
        # Autre édition d'un fichier cité : seule la saisie de ses offres compte, pas celle du fournisseur entier
        same = [
            o for o in self.by_provider[provider] if _file_name(o.get("offer_url") or "").casefold() == name.casefold()
        ]
        document = self.reader.document(url)
        if document.problem:
            self.manual(provider, name, 0, url, document.problem)
        elif (same and not document.deposited_after(same)) or self._already_known(provider, document):
            self.set_aside += 1
        else:
            self.others.append(Signal(NEW_GRID, provider, name, 0, 0, url, document.deposited))

    def _already_known(self, provider: str, document: Document) -> bool:
        """Une grille du catalogue s'y retrouve en entier : seule l'adresse a changé"""
        for (owner, _), offers in (*self.grids.items(), *self.coming.items()):
            priced = [offer for offer in offers if prices(offer, KWH_FIELDS)]
            if owner == provider and priced and not any(document.lacks(offer, KWH_FIELDS) for offer in priced):
                return True
        return False

    def hint(self, provider: str, offer: str, url: str, hosts: list[str]) -> bool:
        """Adresse plus récente citée par un projet tiers : un indice, vérifié sur le document du fournisseur"""
        offers = self.grids.get((provider, offer))
        if not offers:
            return False
        response, problem = self.reader.get(url)
        if problem:
            self.manual(provider, offer, len(offers), url, "hint" if problem == "dead_link" else problem)
            return True
        found = re.search(rb"price_url:\s*[\"']([^\"'\s]+)[\"']", response.body)
        lead = found.group(1).decode("utf-8", "replace") if found else ""
        if not is_web_address(lead) or urlsplit(lead).scheme != "https" or urlsplit(lead).hostname not in hosts:
            self.manual(provider, offer, len(offers), url, "hint")
            return True
        if all(o.get("offer_url") != lead for o in offers):
            self.other_address(provider, offer, lead)
        return True

    def other_address(self, provider: str, offer: str, url: str) -> None:
        """Grille d'une offre trouvée à une autre adresse que celle du catalogue"""
        offers = self.grids[provider, offer]
        # Nos offres sans adresse ne prétendent pas suivre cette grille
        followed = [o for o in offers if o.get("offer_url")] or offers
        document = self.reader.document(url)
        # L'abonnement compte ici : une nouvelle édition peut ne changer que lui
        missing = [] if document.problem else self.outdated(document, followed, (*KWH_FIELDS, "subscription_price"))
        if document.problem:
            self.manual(provider, offer, len(offers), url, document.problem)
        elif not missing or not document.deposited_after(followed):
            self.set_aside += 1
        elif document.has_image:
            self.manual(provider, offer, len(offers), url, "image")
        else:
            self.keep(Signal(NEW_ADDRESS, provider, offer, len(missing), len(offers), url, document.deposited))

    def signals(self) -> tuple[Signal, ...]:
        for reason, url, offers in self.pending:
            by_provider = defaultdict(list)
            for offer in offers:
                if self.key[id(offer)] not in self.strong:  # La grille a déjà sa ligne
                    by_provider[self.key[id(offer)][0]].append(offer)
            for provider, touched in by_provider.items():
                self.manual(provider, self._names(touched), len(touched), url, reason)
        for (provider, url, reason), offers in self.closed_pages.items():
            self.manual(provider, self._names(offers), len(offers), url, reason)
        for provider, offers in self.by_provider.items():
            if missing := [offer for offer in offers if not offer.get("offer_url")]:
                signal = Signal(
                    MANUAL, provider, self._names(missing), len(missing), len(offers), "", reason="no_address"
                )
                self.others.append(signal)
        found = {*self.strong.values(), *self.others}
        return tuple(sorted(found, key=lambda s: (KINDS.index(s.kind), s.provider, s.offer, s.reason, s.url)))

    @staticmethod
    def _names(offers: list[dict]) -> str:
        return " · ".join(sorted({offer["name"] for offer in offers}))


def _activity(reader: Reader, url: str) -> date | None:
    """Date du dernier commit du projet tiers, facultative : elle dit seulement s'il vit encore"""
    response, problem = reader.get(url)
    try:
        return None if problem else _instant(json.loads(response.body)[0]["commit"]["committer"]["date"]).date()
    except (ValueError, LookupError, TypeError):
        return None


def run(offers, providers, config: dict, fetch, *, pause: float = 3.0, sleep=time.sleep) -> Report:
    """Vérifie les grilles sans conserver les documents."""
    now = datetime.now(UTC)
    reader = Reader(fetch, config.get("never_contact", []), pause, sleep)
    watch = _Watch(*in_force(offers, now), providers, reader)
    documents, read = watch.cited_documents()
    for page in config.get("offer_pages", []):
        watch.offer_page(page["provider"], page["offer"], page["url"], page.get("links"))
    for page in config.get("grid_pages", []):
        watch.grid_page(page["provider"], page["url"], page["links"])
    hints = config.get("hints", {})
    followed = [watch.hint(f["provider"], f["offer"], f["url"], hints["hosts"]) for f in hints.get("files", [])]
    updated = _activity(reader, hints["activity"]) if any(followed) and hints.get("activity") else None
    return Report(watch.signals(), documents, read, watch.set_aside, updated)


# --- Rapport ---


def _safe(text: str) -> str:
    """Nom du catalogue rendu inerte : ni mise en forme, ni lien, ni mention, ni renvoi vers une issue"""
    text = re.sub(r"([\\`*_{}\[\]<>|~&])", r"\\\1", " ".join(text.split()))
    # GitHub notifie et crée ses liens d'après le texte rendu : échapper ne suffit pas, il faut couper le motif
    return re.sub(r"(@|#|:(?=//)|www(?=\.))", "\\1\u200b", text)


def _line(signal: Signal) -> str:
    noun = "offre" if signal.affected == 1 else "offres"
    parts = [f"{signal.affected} {noun} sur {signal.total}"] if signal.total else []
    if signal.reason:
        parts.insert(0, REASONS[signal.reason])
    if signal.deposited:
        parts.insert(0, f"document déposé le {signal.deposited:%d/%m/%Y}")
    if signal.url.startswith(("http://", "https://")):
        # `%` gardé : l'adresse du catalogue est déjà encodée
        parts.append(f"[lien]({quote(signal.url, safe=':/?#&=+,;%~$!')})")
    return f"- **{LABELS[signal.kind]}**, {_safe(signal.provider)}, {_safe(signal.offer)} : {', '.join(parts)}"


MARKER = re.compile(r"<!-- catalogue-watch:([0-9a-f: ]*) -->")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _lasting(previous: str | None, report: Report) -> tuple[set[str], set[str]]:
    """
    Empreintes « fournisseur:signal » du rapport précédent et de celui-ci, pannes neutralisées

    Un site injoignable cache ses signaux sans les résoudre : ceux du rapport précédent sont reportés jusqu'à son retour.
    """
    marker = MARKER.search(previous or "")
    before = set(marker.group(1).split()) if marker else set()
    down = {_digest(signal.provider) for signal in report.signals if signal.reason == "unreachable"}
    now = {f"{_digest(s.provider)}:{_digest(repr(s))}" for s in report.signals if s.reason != "unreachable"}
    return before, now | {entry for entry in before if entry.split(":")[0] in down}


def render(report: Report, today: date, previous: str | None = None) -> str:
    """Présente le bilan en Markdown français ; `previous` garde la trace des signaux qu'une panne cache."""
    sections = (
        ("Écarts à vérifier", [s for s in report.signals if s.kind not in (PRICES_MISSING, MANUAL)]),
        ("L'adresse citée ne porte pas nos prix", [s for s in report.signals if s.kind == PRICES_MISSING]),
        ("À lire à la main", [s for s in report.signals if s.kind == MANUAL]),
    )
    lines = [
        f"Dernier passage : {today:%d/%m/%Y}. Documents lus : {report.documents_read} / {report.documents}.",
        "",
        "Contrôle automatique des grilles citées par le catalogue. Il ne corrige rien : chaque ligne est à vérifier "
        "avant de toucher à une offre. Un lien montre un document plus récent que notre saisie, "
        "pas forcément le dernier publié.",
    ]
    for title, signals in sections:
        if signals:
            lines += ["", f"### {title}", "", *map(_line, signals)]
    if not report.signals:
        lines += ["", "Aucun écart."]
    lines += ["", f"Grilles vues et écartées (plus anciennes que notre saisie, ou mêmes prix) : {report.set_aside}."]
    if report.hints_updated:
        lines.append(f"Dernière mise à jour du projet tiers qui sert d'indice : {report.hints_updated:%d/%m/%Y}.")
    return "\n".join([*lines, "", f"<!-- catalogue-watch:{' '.join(sorted(_lasting(previous, report)[1]))} -->", ""])


def changed(previous: str | None, report: Report) -> bool:
    """Compare les signaux durables au rapport précédent."""
    before, now = _lasting(previous, report)
    return before != now


# --- Exécution ---


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class _PublicPeer:
    """Refuse une IP interne une fois connecté, avant toute requête : le nom ne peut plus changer d'IP ensuite"""

    def connect(self) -> None:
        super().connect()
        if not ipaddress.ip_address(self.sock.getpeername()[0].split("%")[0]).is_global:
            self.close()
            raise OSError("adresse interne refusée")


class _PublicHTTP(_PublicPeer, http.client.HTTPConnection):
    pass


class _PublicHTTPS(_PublicPeer, http.client.HTTPSConnection):
    pass


class _PublicHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PublicHTTP, req)


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPS, req)


def public_fetch(url: str) -> Response:
    """Lecture réelle : les adresses viennent de contributions, elles ne doivent mener qu'à des sites publics."""
    return http_fetch(url, handlers=(_PublicHTTPHandler, _PublicHTTPSHandler))


def http_fetch(url: str, timeout: float = 40, handlers: tuple = ()) -> Response:
    """Lit une adresse et sa date de dernière modification, sans relance ni redirection suivie."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.build_opener(_NoRedirect, *handlers).open(request, timeout=timeout) as reply:
            body = reply.read(MAX_BYTES + 1)
            # Une coupure en route rend un corps partiel sans erreur : une panne, pas un document illisible
            if len(body) > MAX_BYTES or len(body) < int(reply.headers["Content-Length"] or 0):
                return Response(None)
            try:
                modified = parsedate_to_datetime(reply.headers["Last-Modified"])
            except (TypeError, ValueError):
                modified = None
            if modified and not modified.tzinfo:
                modified = modified.replace(tzinfo=UTC)
            return Response(reply.status, body, modified)
    except urllib.error.HTTPError as error:
        with error:
            return Response(error.code, location=error.headers.get("Location") or "")
    except (OSError, http.client.HTTPException, ValueError):
        return Response(None)


def main(argv: list[str], fetch=public_fetch, sleep=time.sleep) -> int:
    """Effectue le contrôle et écrit le rapport en cas de succès."""
    parser = argparse.ArgumentParser(description="Contrôle les grilles du catalogue, sans rien corriger")
    parser.add_argument("--catalogue", default=f"{API}/offers", help="URL ou fichier des offres")
    parser.add_argument("--providers", default=f"{API}/providers", help="URL ou fichier des fournisseurs")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("pages.json"))
    parser.add_argument("--previous", type=Path, help="rapport du passage précédent, s'il existe")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        offers, providers = load_catalogue(args.catalogue, args.providers, fetch)
    except CatalogueError as error:
        print(f"Contrôle impossible : {error}", file=sys.stderr)
        return 1
    report = run(offers, providers, json.loads(args.config.read_text(encoding="utf-8")), fetch, sleep=sleep)
    if not report.documents_read:
        print(f"Contrôle impossible : aucun des {report.documents} documents n'a pu être lu", file=sys.stderr)
        return 1
    previous = args.previous.read_text(encoding="utf-8") if args.previous and args.previous.exists() else None
    args.output.write_text(render(report, date.today(), previous), encoding="utf-8")
    print(f"changed={str(changed(previous, report)).lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
