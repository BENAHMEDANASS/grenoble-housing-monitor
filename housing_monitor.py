"""Zero-token multi-site Grenoble/Isere & Chambery housing finder and monitor.

Searches open public housing platforms over HTTP (0 AI tokens, no browser,
no anti-bot bypasses):
  1. CROUS (trouverunlogement.lescrous.fr)
  2. La Carte des Colocs (lacartedescolocs.fr - colocations & locations)
  3. Colocation-adulte.fr (colocation-adulte.fr - offers only)
  4. ToitChezMoi (toitchezmoi.com - housing in exchange for services)

Applies strict personal/visa filters, scores listings to rank the best matches,
and dispatches instant Telegram, Windows Toast, and sound alerts for new deals.
"""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timedelta
import html
from html.parser import HTMLParser
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

try:
    import winsound
except ImportError:
    winsound = None  # Linux / GitHub Actions runner

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
SEEN_PATH = BASE_DIR / "seen_listings.json"
CACHE_PATH = BASE_DIR / "listing_cache.json"
COMMUTE_CACHE_PATH = BASE_DIR / "commute_cache.json"
LOG_PATH = BASE_DIR / "monitor.log"

CROUS_BASE_URL = "https://trouverunlogement.lescrous.fr"
CROUS_SEARCH_PATH = "/tools/48/search"

# Laboratoire GAEL: 1241 rue des residences, 38400 Saint-Martin-d'Heres
GAEL_LAT = 45.1912
GAEL_LON = 5.7695
MTAG_OTP_URL = "https://data.mobilites-m.fr/api/routers/default/plan"

CITY_FALLBACK_COORDS: dict[str, tuple[float, float]] = {
    "grenoble": (45.1885, 5.7245),
    "saint-martin-d-heres": (45.1822, 5.7654),
    "saint-martin-d'heres": (45.1822, 5.7654),
    "gieres": (45.1835, 5.7920),
    "echirolles": (45.1428, 5.7180),
    "fontaine": (45.1932, 5.6848),
    "sassenage": (45.2110, 5.6650),
    "meylan": (45.2085, 5.7795),
    "la tronche": (45.2060, 5.7440),
    "eybens": (45.1485, 5.7505),
    "seyssins": (45.1565, 5.6795),
    "seyssinet": (45.1790, 5.6895),
    "voiron": (45.3665, 5.5905),
    "rives": (45.3510, 5.5020),
    "chambery": (45.5646, 5.9178),
    "la ravoire": (45.5572, 5.9675),
    "la-ravoire": (45.5572, 5.9675),
}

DEFAULT_CONFIG: dict = {
    "sources": {
        "crous": False,
        "lacartedescolocs": True,
        "colocation_adulte": True,
        "toitchezmoi": True,
    },
    "max_room_budget_eur": 300,
    "max_studio_budget_eur": 450,
    "cache_ttl_seconds": 43200,
    "crous": {
        "location_name": "Grenoble",
        "bounds": "5.127816426667568_45.98932892799955_6.663155782136317_44.692088041727814",
        "occupation_modes": ["alone", "house_sharing"],
    },
    "lacartedescolocs_paths": [
        "/colocations/fr/auvergne-rhone-alpes/grenoble",
        "/colocations/fr/auvergne-rhone-alpes/saint-martin-d-heres",
        "/colocations/fr/auvergne-rhone-alpes/fontaine",
        "/colocations/fr/auvergne-rhone-alpes/echirolles",
        "/colocations/fr/auvergne-rhone-alpes/chambery",
        "/locations/fr/auvergne-rhone-alpes/grenoble",
        "/locations/fr/auvergne-rhone-alpes/chambery",
    ],
    "colocation_adulte_cities": [
        "grenoble",
        "chambery",
        "echirolles",
        "saint-martin-d-heres",
        "la-ravoire",
    ],
    "toitchezmoi_city_slugs": [
        "grenoble",
        "fontaine",
        "sassenage",
        "echirolles",
        "saint-martin-d-heres",
        "gieres",
        "meylan",
        "chambery",
        "la-ravoire",
        "voiron",
        "rives",
        "eybens",
        "seyssins",
        "seyssinet-pariset",
        "la-tronche",
        "saint-egreve",
        "domene",
    ],
    "toitchezmoi_geo_bounds": {
        "min_lat": 45.05,
        "max_lat": 45.75,
        "min_lon": 5.45,
        "max_lon": 6.20,
    },
    "allowed_postal_prefixes": ["38"],
    "allowed_postal_codes": ["73000", "73490", "73290"],
    "allowed_city_keywords": [
        "grenoble",
        "saint-martin-d'heres",
        "saint-martin-dheres",
        "gieres",
        "echirolles",
        "fontaine",
        "sassenage",
        "meylan",
        "voiron",
        "rives",
        "saint-egreve",
        "seyssinet",
        "seyssins",
        "eybens",
        "la tronche",
        "chambery",
        "la ravoire",
    ],
    "excluded_keywords": [
        "la villeneuve",
        "village olympique",
        "arlequin",
        "mistral",
        "teisseire",
        "abbaye",
        "lys rouge",
    ],
    "female_only_keywords": [
        "femme uniquement",
        "femmes uniquement",
        "uniquement femme",
        "uniquement femmes",
        "etudiante uniquement",
        "etudiantes uniquement",
        "pour une etudiante",
        "une etudiante",
        "reserve aux femmes",
        "reservee aux femmes",
        "reserve aux filles",
        "colocation feminine",
        "coloc feminine",
        "entre femmes",
        "entre filles",
        "coloc queer ou femmes",
        "jeune fille uniquement",
        "fille uniquement",
        "dame uniquement",
        "entre mamans",
    ],
    "car_required_keywords": [
        "permis de conduire",
        "permis b obligatoire",
        "permis b exige",
        "permis indispensable",
        "vehicule indispensable",
        "voiture indispensable",
        "avoir le permis",
        "etre vehicule",
    ],
    "visale_required_keywords": [
        "visale obligatoire",
        "garantie visale exigee",
        "garantie visale obligatoire",
        "visale exigee",
        "visale indispensable",
    ],
    "incompatible_schedule_keywords": [
        "sortie d'ecole",
        "sortie ecole",
        "chercher a l'ecole",
        "garder les enfants la journee",
    ],
    "check_interval_seconds": 300,
    "jitter_seconds": 30,
    "enable_windows_toast": True,
    "enable_sound": True,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
}


def strip_accents(text: str) -> str:
    """Return lowercase ASCII-folded text for resilient keyword matching."""
    nfkd = unicodedata.normalize("NFKD", text)
    cleaned = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", cleaned).lower().strip()


def clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def strip_tags(raw_html: str) -> str:
    no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    return clean_ws(re.sub(r"<[^>]+>", " ", no_scripts))


def fetch_text(url: str, timeout: int = 20) -> str:
    """Fetch public HTML/XML over HTTP with standard browser headers."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_cached(url: str, cache: dict, ttl_seconds: int, logger: logging.Logger) -> str | None:
    """Return cached detail HTML if fresh; otherwise fetch and store in cache."""
    now_ts = time.time()
    entry = cache.get(url)
    if entry and (now_ts - entry.get("ts", 0)) < ttl_seconds:
        return entry.get("body")

    time.sleep(0.25)
    try:
        body = fetch_text(url)
        cache[url] = {"ts": now_ts, "status": 200, "body": body}
        return body
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            cache[url] = {"ts": now_ts, "status": exc.code, "body": None}
            return None
        logger.warning("HTTP %s fetching %s", exc.code, url)
        return None
    except Exception as exc:
        logger.warning("Error fetching %s: %s", url, exc)
        return None


def extract_ld_json_objects(raw_html: str) -> list[dict]:
    """Extract parsed JSON-LD objects from HTML script tags."""
    objects: list[dict] = []
    for raw in re.findall(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', raw_html, re.S | re.I):
        try:
            parsed = json.loads(raw.strip())
            if isinstance(parsed, dict):
                objects.append(parsed)
            elif isinstance(parsed, list):
                objects.extend(item for item in parsed if isinstance(item, dict))
        except json.JSONDecodeError:
            continue
    return objects


# ---------------------------------------------------------------------------
# Source 1: CROUS (trouverunlogement.lescrous.fr)
# ---------------------------------------------------------------------------

class CrousCardParser(HTMLParser):
    """Parse accommodation cards from CROUS search HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.listings: list[dict] = []
        self._in_card = False
        self._card_depth = 0
        self._current: dict | None = None
        self._in_title_link = False
        self._in_desc = False
        self._in_detail = False
        self._in_badge = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = (attr_map.get("class") or "").split()

        if tag == "div" and "fr-card" in cls and not self._in_card:
            self._in_card = True
            self._card_depth = 1
            self._current = {
                "id": "",
                "url": "",
                "title": "",
                "address": "",
                "details": [],
                "price_text": "",
            }
            return

        if not self._in_card:
            return

        if tag == "div":
            self._card_depth += 1

        if tag == "a":
            href = attr_map.get("href") or ""
            if "/accommodations/" in href and self._current is not None:
                self._in_title_link = True
                self._buf = []
                self._current["url"] = href if href.startswith("http") else f"{CROUS_BASE_URL}{href}"
                match = re.search(r"/accommodations/(\d+)", href)
                if match:
                    self._current["id"] = match.group(1)
        elif tag == "p" and "fr-card__desc" in cls:
            self._in_desc = True
            self._buf = []
        elif tag == "li" and "fr-card__detail" in cls:
            self._in_detail = True
            self._buf = []
        elif tag == "p" and "fr-badge" in cls:
            self._in_badge = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_card:
            return
        if tag == "a" and self._in_title_link:
            if self._current is not None:
                self._current["title"] = clean_ws("".join(self._buf))
            self._in_title_link = False
        elif tag == "p" and self._in_desc:
            if self._current is not None:
                self._current["address"] = clean_ws("".join(self._buf))
            self._in_desc = False
        elif tag == "li" and self._in_detail:
            detail = clean_ws("".join(self._buf))
            if detail and self._current is not None:
                self._current["details"].append(detail)
            self._in_detail = False
        elif tag == "p" and self._in_badge:
            badge = clean_ws("".join(self._buf))
            if badge and self._current is not None and not self._current["price_text"]:
                self._current["price_text"] = badge
            self._in_badge = False
        elif tag == "div":
            self._card_depth -= 1
            if self._card_depth <= 0:
                if self._current and self._current.get("id"):
                    self.listings.append(self._current)
                self._in_card = False
                self._current = None

    def handle_data(self, data: str) -> None:
        if self._in_title_link or self._in_desc or self._in_detail or self._in_badge:
            self._buf.append(data)


def parse_price_numbers(price_text: str) -> tuple[float | None, float | None]:
    nums = re.findall(r"\d+(?:[.,]\d+)?", price_text)
    if not nums:
        return None, None
    values = [float(n.replace(",", ".")) for n in nums]
    return min(values), max(values)


def fetch_crous_listings(cfg: dict, logger: logging.Logger) -> list[dict]:
    """Fetch and normalize CROUS accommodations for Isere + Chambery."""
    crous_cfg = cfg.get("crous", {})
    max_price = int(cfg.get("max_studio_budget_eur", 450))
    results: list[dict] = []

    def build_url(page: int) -> str:
        params: list[tuple[str, str]] = [("maxPrice", str(max_price))]
        for mode in crous_cfg.get("occupation_modes", ["alone", "house_sharing"]):
            params.append(("occupationModes", mode))
        params.append(("bounds", crous_cfg["bounds"]))
        params.append(("locationName", crous_cfg.get("location_name", "Grenoble")))
        if page > 1:
            params.append(("page", str(page)))
        return f"{CROUS_BASE_URL}{CROUS_SEARCH_PATH}?{urllib.parse.urlencode(params)}"

    try:
        first_html = fetch_text(build_url(1))
    except Exception as exc:
        logger.warning("CROUS fetch failed: %s", exc)
        return results

    raw_cards: list[dict] = []
    parser = CrousCardParser()
    parser.feed(first_html)
    parser.close()
    raw_cards.extend(parser.listings)

    page_match = re.search(r"page\s+\d+\s+sur\s+(\d+)", first_html, re.IGNORECASE)
    total_pages = max(1, int(page_match.group(1))) if page_match else 1
    for page in range(2, min(total_pages, 6) + 1):
        time.sleep(0.35)
        try:
            html_page = fetch_text(build_url(page))
        except Exception as exc:
            logger.warning("CROUS page %d fetch failed: %s", page, exc)
            break
        p = CrousCardParser()
        p.feed(html_page)
        p.close()
        raw_cards.extend(p.listings)

    for card in raw_cards:
        min_p, max_p = parse_price_numbers(card.get("price_text", ""))
        details_str = ", ".join(card.get("details", []))
        is_coloc = "colocation" in strip_accents(details_str)
        results.append({
            "uid": f"crous:{card['id']}",
            "source": "CROUS",
            "title": card["title"],
            "location": card["address"],
            "price_eur": min_p,
            "price_text": card["price_text"] or "N/A",
            "kind": "coloc" if is_coloc else "studio",
            "description": f"CROUS {details_str}",
            "wanted_gender": "",
            "url": card["url"],
        })
    return results


# ---------------------------------------------------------------------------
# Source 2: La Carte des Colocs (lacartedescolocs.fr)
# ---------------------------------------------------------------------------

def _extract_lcdc_price(title: str, desc: str) -> tuple[float | None, str, bool]:
    """Return (monthly_eur, price_text, is_hors_charges)."""
    m_title = re.search(r"(\d+(?:[.,]\d+)?)\s*€\s*/\s*mois", title, re.I)
    base_price = float(m_title.group(1).replace(",", ".")) if m_title else None

    norm_desc = strip_accents(desc)
    hc_hint = any(
        kw in norm_desc
        for kw in ("hors charges", "+ charges", "en sus", "charges en plus", "a diviser", "a partager")
    )
    if base_price is not None:
        return base_price, f"{int(base_price) if base_price.is_integer() else base_price} €/mois", hc_hint

    m_desc = re.search(r"(\d{2,4})\s*(?:€|euros?)", desc, re.I)
    if m_desc:
        val = float(m_desc.group(1))
        return val, f"{int(val)} €/mois", hc_hint
    return None, "Prix non precise", hc_hint


def fetch_lacartedescolocs_listings(cfg: dict, cache: dict, logger: logging.Logger) -> list[dict]:
    """Fetch public colocation & location listings from La Carte des Colocs."""
    ttl = int(cfg.get("cache_ttl_seconds", 43200))
    candidate_urls: dict[str, tuple[str, str]] = {}

    for path in cfg.get("lacartedescolocs_paths", []):
        search_url = f"https://www.lacartedescolocs.fr{path}"
        is_location = path.startswith("/locations/")
        city_hint = path.rstrip("/").split("/")[-1].replace("-", " ").title()
        try:
            search_html = fetch_text(search_url)
        except Exception as exc:
            logger.warning("LaCarteDesColocs search failed (%s): %s", path, exc)
            continue

        for obj in extract_ld_json_objects(search_html):
            if obj.get("@type") == "SearchResultsPage":
                items = obj.get("mainEntity", {}).get("itemListElement", [])
                for entry in items:
                    u = entry.get("url") or entry.get("item", {}).get("url")
                    if u and u not in candidate_urls:
                        candidate_urls[u] = ("studio" if is_location else "coloc", city_hint)
        time.sleep(0.25)

    results: list[dict] = []
    for url, (kind, city_hint) in candidate_urls.items():
        detail_html = fetch_cached(url, cache, ttl, logger)
        if not detail_html:
            continue

        listing_obj = None
        for obj in extract_ld_json_objects(detail_html):
            if obj.get("@type") == "RealEstateListing":
                listing_obj = obj
                break
        if not listing_obj:
            continue

        title = clean_ws(str(listing_obj.get("name", "")))
        desc = clean_ws(str(listing_obj.get("description", "")))
        price_eur, price_text, hc_hint = _extract_lcdc_price(title, desc)
        if hc_hint and "HC" not in price_text:
            price_text = f"{price_text} (verifier charges)"

        slug = url.rstrip("/").split("/")[-1]
        city_match = re.search(r"\b(?:à|a)\s+([^|]+)", title)
        location = clean_ws(city_match.group(1)) if city_match else city_hint

        lat_m = re.search(r'property="place:location:latitude"\s+content="(-?\d+\.\d+)"', detail_html, re.I)
        lon_m = re.search(r'property="place:location:longitude"\s+content="(-?\d+\.\d+)"', detail_html, re.I)
        lat = float(lat_m.group(1)) if lat_m else None
        lon = float(lon_m.group(1)) if lon_m else None

        # On /locations/, keep only standalone rooms/studios (not huge multi-bedroom full apartments)
        if kind == "studio" and re.search(r"\b(?:[3-9]|1\d)\s*(?:pièces|pieces|chambres)\b", strip_accents(title)):
            kind = "coloc"

        results.append({
            "uid": f"lcdc:{slug}",
            "source": "LaCarteDesColocs",
            "title": title,
            "location": location,
            "lat": lat,
            "lon": lon,
            "coords_approx": False,
            "price_eur": price_eur,
            "price_text": price_text,
            "kind": kind,
            "description": desc,
            "wanted_gender": "",
            "url": url,
        })
    return results


# ---------------------------------------------------------------------------
# Source 3: Colocation-adulte.fr
# ---------------------------------------------------------------------------

def fetch_colocation_adulte_listings(cfg: dict, cache: dict, logger: logging.Logger) -> list[dict]:
    """Fetch 'PROPOSE' housing offers from Colocation-adulte.fr."""
    ttl = int(cfg.get("cache_ttl_seconds", 43200))
    max_room = float(cfg.get("max_room_budget_eur", 300))
    cards_by_id: dict[str, dict] = {}

    for city in cfg.get("colocation_adulte_cities", []):
        url = f"https://www.colocation-adulte.fr/colocation-a-{city}/colocataire/{city}"
        try:
            page_html = fetch_text(url)
        except Exception as exc:
            logger.warning("Colocation-adulte search failed (%s): %s", city, exc)
            continue

        for art in re.findall(r"<article[^>]*>.*?</article>", page_html, re.S):
            if "propose" not in art.lower() or "fiche-propose" not in art.lower():
                continue

            href_m = re.search(r'href="([^"]*/chambre-a-louer/[^"]*-(\d+)[^"]*)"', art)
            if not href_m:
                continue
            raw_href, ad_id = href_m.group(1), href_m.group(2)
            clean_url = urllib.parse.urljoin("https://www.colocation-adulte.fr", raw_href.split("?")[0])
            if ad_id in cards_by_id:
                continue

            card_text = strip_tags(art)
            # Pre-filter card price so we only open detail pages within budget
            is_free = "loyer gratuit" in strip_accents(card_text) or "gratuit" in strip_accents(card_text)
            price_m = re.search(r"loyer\s*[:\s]*(\d+(?:[.,]\d+)?)\s*€", strip_accents(card_text))
            card_price = 0.0 if is_free else (float(price_m.group(1).replace(",", ".")) if price_m else None)
            if card_price is not None and card_price > max_room:
                continue

            cards_by_id[ad_id] = {
                "ad_id": ad_id,
                "url": clean_url,
                "card_text": card_text,
                "card_price": card_price,
                "city_hint": city.replace("-", " ").title(),
            }
        time.sleep(0.25)

    results: list[dict] = []
    for ad_id, card in cards_by_id.items():
        detail_html = fetch_cached(card["url"], cache, ttl, logger)
        if not detail_html:
            continue

        meta_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', detail_html, re.I)
        meta_desc = clean_ws(meta_m.group(1)) if meta_m else ""

        title_m = re.search(r"<h1[^>]*>(.*?)</h1>", detail_html, re.S | re.I)
        title = strip_tags(title_m.group(1)) if title_m else meta_desc[:100]

        # Extract structured info-item pairs; the first "Genre" is sought tenant gender
        pairs = re.findall(
            r'class="info-label"[^>]*>(.*?)</span>\s*<span[^>]*class="info-value"[^>]*>(.*?)</span>',
            detail_html,
            re.S,
        )
        wanted_gender = ""
        location = card["city_hint"]
        for raw_k, raw_v in pairs:
            k = strip_accents(strip_tags(raw_k))
            v = strip_tags(raw_v)
            if k == "genre" and not wanted_gender:
                wanted_gender = v
                break

        loc_m = re.search(r"proposée par [^à]+à\s+([^:]+):", meta_desc, re.I)
        if loc_m:
            location = clean_ws(loc_m.group(1))
        dept_m = re.search(r"\b(is[èe]re|savoie)\s*\(\d{2}\)", card["card_text"], re.I)
        if dept_m and dept_m.group(1).lower() not in location.lower():
            location = f"{location} ({dept_m.group(1)})"

        desc_m = re.search(r'<div[^>]*class="[^"]*description[^"]*"[^>]*>(.*?)</div>', detail_html, re.S)
        desc_text = strip_tags(desc_m.group(1)) if desc_m else ""
        full_desc = f"{meta_desc} | {desc_text}".strip(" |")

        price_eur = card["card_price"]
        if price_eur is None:
            if "loyer gratuit" in strip_accents(meta_desc):
                price_eur = 0.0
            else:
                pm = re.search(r"loyer\s*[:\s]*(\d+(?:[.,]\d+)?)\s*€", strip_accents(full_desc))
                if pm:
                    price_eur = float(pm.group(1).replace(",", "."))

        price_text = "0 € (Gratuit)" if price_eur == 0 else (
            f"{int(price_eur)} €/mois" if price_eur is not None else "Prix non precise"
        )

        results.append({
            "uid": f"ca:{ad_id}",
            "source": "ColocationAdulte",
            "title": title,
            "location": location,
            "price_eur": price_eur,
            "price_text": price_text,
            "kind": "service_room",
            "description": full_desc,
            "wanted_gender": wanted_gender,
            "url": card["url"],
        })
    return results


# ---------------------------------------------------------------------------
# Source 4: ToitChezMoi (toitchezmoi.com)
# ---------------------------------------------------------------------------

def fetch_toitchezmoi_listings(cfg: dict, cache: dict, logger: logging.Logger) -> list[dict]:
    """Fetch hosts in target Isere/Savoie cities via ToitChezMoi's public sitemap."""
    ttl = int(cfg.get("cache_ttl_seconds", 43200))
    target_slugs = set(cfg.get("toitchezmoi_city_slugs", []))
    bounds = cfg.get("toitchezmoi_geo_bounds", {})
    min_lat = float(bounds.get("min_lat", 45.05))
    max_lat = float(bounds.get("max_lat", 45.75))
    min_lon = float(bounds.get("min_lon", 5.45))
    max_lon = float(bounds.get("max_lon", 6.20))

    try:
        sm_xml = fetch_text("https://www.toitchezmoi.com/sitemap-fr-hosts-1.xml")
    except Exception as exc:
        logger.warning("ToitChezMoi sitemap fetch failed: %s", exc)
        return []

    candidate_urls: list[str] = []
    for url in re.findall(r"<loc>(.*?)</loc>", sm_xml):
        city_slug = strip_accents(url.rstrip("/").split("/")[-1])
        if city_slug in target_slugs:
            candidate_urls.append(url)

    results: list[dict] = []
    for url in candidate_urls:
        detail_html = fetch_cached(url, cache, ttl, logger)
        if not detail_html:
            continue

        # Verify coordinates lie in the Grenoble/Chambery basin (avoids homonym cities like Fontaine 90/21)
        coords_m = re.findall(
            r"(?:latitude|lat)[^0-9-]{1,10}(-?\d+\.\d+).*?(?:longitude|lng|lon)[^0-9-]{1,10}(-?\d+\.\d+)",
            detail_html,
            re.S | re.I,
        )
        in_basin = False
        host_lat: float | None = None
        host_lon: float | None = None
        for lat_s, lon_s in coords_m:
            lat_v, lon_v = float(lat_s), float(lon_s)
            if min_lat <= lat_v <= max_lat and min_lon <= lon_v <= max_lon:
                in_basin = True
                host_lat, host_lon = lat_v, lon_v
                break
        if coords_m and not in_basin:
            continue

        acc_obj = None
        for obj in extract_ld_json_objects(detail_html):
            if obj.get("@type") == "Accommodation":
                acc_obj = obj
                break
        if not acc_obj:
            continue

        title = clean_ws(str(acc_obj.get("name", "")))
        desc = clean_ws(str(acc_obj.get("description", "")))
        locality = clean_ws(str(acc_obj.get("address", {}).get("addressLocality", "")))
        services = clean_ws(str(acc_obj.get("offers", {}).get("description", "")))
        host_name = clean_ws(str(acc_obj.get("offers", {}).get("offeredBy", {}).get("name", "")))

        fee_m = re.search(r"Participation aux frais\s*:\s*(\d+(?:[.,]\d+)?)\s*€", detail_html, re.I)
        if fee_m:
            price_eur = float(fee_m.group(1).replace(",", "."))
            price_text = f"{int(price_eur)} €/mois"
        else:
            price_eur = 0.0
            price_text = "0 € (Gratuit)"

        uuid_part = url.rstrip("/").split("/")[-2]
        full_desc = f"Hote: {host_name} | Services: {services} | {desc}".strip(" |")

        results.append({
            "uid": f"tcm:{uuid_part}",
            "source": "ToitChezMoi",
            "title": title,
            "location": locality,
            "lat": host_lat,
            "lon": host_lon,
            "coords_approx": False,
            "price_eur": price_eur,
            "price_text": price_text,
            "kind": "service_room",
            "description": full_desc,
            "wanted_gender": "",
            "url": url,
        })
    return results


# ---------------------------------------------------------------------------
# Commute & Distance Calculation to Laboratoire GAEL (M TAG + TER fallback)
# ---------------------------------------------------------------------------

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in kilometers between two coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def next_weekday_str() -> str:
    """Return the next Monday-Friday date (YYYY-MM-DD) for live GTFS queries."""
    dt = datetime.now() + timedelta(days=1)
    while dt.weekday() >= 5:
        dt += timedelta(days=1)
    return dt.strftime("%Y-%m-%d")


def resolve_coords(item: dict) -> tuple[float | None, float | None, bool]:
    """Return (lat, lon, is_approx) using exact listing coords or city fallback."""
    if item.get("lat") is not None and item.get("lon") is not None:
        return float(item["lat"]), float(item["lon"]), bool(item.get("coords_approx", False))
    norm_loc = strip_accents(f"{item.get('location', '')} {item.get('title', '')}")
    for city, coords in CITY_FALLBACK_COORDS.items():
        if strip_accents(city) in norm_loc:
            return coords[0], coords[1], True
    return None, None, True


def _format_otp_legs(itin: dict) -> str:
    parts: list[str] = []
    for leg in itin.get("legs", []):
        mode = leg.get("mode", "")
        mins = max(1, round(leg.get("duration", 0) / 60))
        if mode == "WALK":
            if leg.get("duration", 0) >= 60:
                parts.append(f"Marche {mins}m")
        else:
            route = leg.get("routeShortName") or mode
            parts.append(f"{mode} {route} {mins}m")
    return " + ".join(parts) if parts else "Transit"


def compute_commute_to_gael(item: dict, commute_cache: dict, logger: logging.Logger) -> tuple[int | None, str]:
    """Compute door-to-door Tram/Bus commute time & distance to Laboratoire GAEL."""
    lat, lon, is_approx = resolve_coords(item)
    if lat is None or lon is None:
        return None, "Distance inconnue"

    dist_km = haversine_km(lat, lon, GAEL_LAT, GAEL_LON)
    norm_loc = strip_accents(f"{item.get('location', '')} {item.get('title', '')}")
    approx_tag = " [centre-ville]" if is_approx else ""

    cache_key = f"{lat:.4f},{lon:.4f}"
    now_ts = time.time()
    cached = commute_cache.get(cache_key)
    if cached and (now_ts - cached.get("ts", 0)) < 604800:
        dur = cached.get("minutes")
        summary = cached.get("summary", "")
        if summary:
            return dur, f"{summary}{approx_tag} ({dist_km:.1f} km)"

    # Query official Grenoble M TAG OpenTripPlanner API (0 tokens, no API key)
    params = urllib.parse.urlencode({
        "fromPlace": f"{lat},{lon}",
        "toPlace": f"{GAEL_LAT},{GAEL_LON}",
        "mode": "TRANSIT,WALK",
        "date": next_weekday_str(),
        "time": "08:30:00",
        "numItineraries": "6",
        "maxWalkDistance": "1800",
    })
    dur_min: int | None = None
    summary = ""
    try:
        raw = fetch_text(f"{MTAG_OTP_URL}?{params}", timeout=12)
        data = json.loads(raw)
        itins = data.get("plan", {}).get("itineraries", [])
        transit = [
            it for it in itins
            if any(leg.get("mode") not in ("WALK", None) for leg in it.get("legs", []))
        ]
        if transit:
            best = min(transit, key=lambda x: x.get("duration", 999999))
            dur_min = max(1, round(best["duration"] / 60))
            summary = f"~{dur_min} min ({_format_otp_legs(best)})"
        elif itins:
            best_walk = min(itins, key=lambda x: x.get("duration", 999999))
            walk_min = max(1, round(best_walk["duration"] / 60))
            if walk_min <= 25:
                dur_min = walk_min
                summary = f"~{walk_min} min a pied"
    except Exception as exc:
        logger.debug("M TAG OTP lookup failed for %s: %s", cache_key, exc)

    if not summary:
        if "chambery" in norm_loc or "la ravoire" in norm_loc:
            dur_min = 60
            summary = "~55-65 min (TER Chambery -> Gieres 42m + Tram B)"
        elif "voiron" in norm_loc or "rives" in norm_loc:
            dur_min = 45
            summary = "~35-50 min (TER -> Grenoble/Gieres + Tram B/C)"
        else:
            summary = "Trajet M TAG non dispo"

    commute_cache[cache_key] = {"ts": now_ts, "minutes": dur_min, "summary": summary}
    return dur_min, f"{summary}{approx_tag} ({dist_km:.1f} km)"


# ---------------------------------------------------------------------------
# Unified Filtering, Scoring & Alerts
# ---------------------------------------------------------------------------

def evaluate_listing(
    item: dict,
    cfg: dict,
    commute_cache: dict | None = None,
    logger: logging.Logger | None = None,
) -> tuple[bool, int, list[str], str]:
    """Filter and score a normalized listing.

    Returns (accepted, score, tags, reject_reason).
    """
    norm_loc = strip_accents(item.get("location", ""))
    norm_title = strip_accents(item.get("title", ""))
    norm_desc = strip_accents(item.get("description", ""))
    norm_all = f"{norm_title} | {norm_loc} | {norm_desc}"

    # 1. Geographic check
    postal_codes = re.findall(r"\b(\d{5})\b", norm_all)
    allowed_prefixes = tuple(str(p) for p in cfg.get("allowed_postal_prefixes", ["38"]))
    allowed_codes = set(str(c) for c in cfg.get("allowed_postal_codes", ["73000"]))
    city_ok = any(strip_accents(kw) in f"{norm_loc} {norm_title}" for kw in cfg.get("allowed_city_keywords", []))
    cp_ok = any(cp.startswith(allowed_prefixes) or cp in allowed_codes for cp in postal_codes)
    if not (city_ok or cp_ok):
        return False, 0, [], "hors_zone"

    # 2. Excluded neighborhoods
    for bad in cfg.get("excluded_keywords", []):
        if strip_accents(bad) in norm_all:
            return False, 0, [], f"quartier_exclu:{bad}"

    # 3. Gender check
    wanted_gender = strip_accents(item.get("wanted_gender", ""))
    if wanted_gender and "femme" in wanted_gender and "homme" not in wanted_gender:
        return False, 0, [], "femme_uniquement"
    for kw in cfg.get("female_only_keywords", []):
        if strip_accents(kw) in norm_all:
            return False, 0, [], f"femme_uniquement:{kw}"

    # 4. Car / license / incompatible schedule / strict Visale
    for kw in cfg.get("car_required_keywords", []):
        if strip_accents(kw) in norm_all:
            return False, 0, [], f"permis_requis:{kw}"
    for kw in cfg.get("incompatible_schedule_keywords", []):
        if strip_accents(kw) in norm_all:
            return False, 0, [], f"horaire_incompatible:{kw}"
    for kw in cfg.get("visale_required_keywords", []):
        if strip_accents(kw) in norm_all:
            return False, 0, [], f"visale_obligatoire:{kw}"

    # 5. Budget check
    kind = item.get("kind", "coloc")
    max_budget = float(
        cfg.get("max_studio_budget_eur", 450)
        if kind == "studio"
        else cfg.get("max_room_budget_eur", 300)
    )
    price = item.get("price_eur")
    if price is not None and price > max_budget:
        return False, 0, [], f"hors_budget:{price}>{max_budget}"

    # 5b. Commute time & distance to Laboratoire GAEL
    commute_min: int | None = None
    commute_text = "Non calcule"
    if commute_cache is not None and logger is not None:
        commute_min, commute_text = compute_commute_to_gael(item, commute_cache, logger)
        if commute_min is not None and commute_min > 65:
            return False, 0, [], f"trajet_trop_long:{commute_min}m"
    item["commute_min"] = commute_min
    item["commute_text"] = commute_text

    # 6. Scoring (0 - 100)
    score = 0
    tags: list[str] = []

    if price is None:
        score += 10
        tags.append("Prix a verifier")
    elif price == 0:
        score += 40
        tags.append("0 EUR")
    elif price <= 250:
        score += 35
        tags.append("<= 250 EUR")
    elif price <= 300:
        score += 28
        tags.append("<= 300 EUR")
    else:
        score += 15
        tags.append("Studio/CROUS <= 450 EUR")

    if commute_min is not None:
        if commute_min <= 15:
            score += 25
            tags.append(f"~{commute_min} min GAEL")
        elif commute_min <= 30:
            score += 20
            tags.append(f"~{commute_min} min GAEL")
        elif commute_min <= 45:
            score += 15
            tags.append(f"~{commute_min} min GAEL")
        elif commute_min <= 60:
            score += 10
            tags.append(f"~{commute_min} min GAEL")
        else:
            score += 5
            tags.append(f"~{commute_min} min GAEL (limite)")
    elif any(k in norm_all for k in ("saint-martin-d'heres", "saint-martin-dheres", "gieres", "condillac", "gabriel faure", "campus")):
        score += 25
        tags.append("Proche GAEL (SMH/Gieres)")
    elif any(k in norm_all for k in ("grenoble", "fontaine", "echirolles", "meylan", "la tronche", "eybens", "seyssins", "seyssinet")):
        score += 18
        tags.append("Agglo Grenoble")
    else:
        score += 10
        tags.append("Axe TER (Chambery/Voiron/Rives)")

    if any(k in norm_all for k in ("tram b", "tram c")) or "TRAM B" in commute_text or "TRAM C" in commute_text:
        score += 5
        tags.append("Tram B/C")

    if item.get("source") == "CROUS" or any(
        k in norm_all for k in ("bail individuel", "bail mobilite", "bail etudiant", "loi elan", "intergenerationnel")
    ):
        score += 15
        tags.append("Visa-friendly (Bail/ELAN/CROUS)")

    if any(k in norm_all for k in ("tout compris", "charges comprises", "meuble")):
        score += 10
        tags.append("Meuble/CC")

    if any(k in norm_all for k in ("garcons", "masculin", "entre hommes", "garant familial")):
        score += 10
        tags.append("Garcons / Garant familial")

    if "hors charges" in norm_all or "en sus" in norm_all or "a diviser" in norm_all:
        score -= 5
        tags.append("ATTENTION: charges en sus")
    if "visale" in norm_all:
        score -= 5
        tags.append("ATTENTION: mention Visale")

    return True, max(0, min(100, score)), tags, ""


def load_json_file(path: Path, default: dict) -> dict:
    if not path.exists():
        return dict(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return dict(default)


def save_json_file(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        if not os.environ.get("CI"):
            save_json_file(CONFIG_PATH, merged)
    else:
        loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        for k, v in loaded.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v

    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        merged["telegram_bot_token"] = os.environ["TELEGRAM_BOT_TOKEN"].replace("\ufeff", "").strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        merged["telegram_chat_id"] = os.environ["TELEGRAM_CHAT_ID"].replace("\ufeff", "").strip()
    return merged


def play_alert_sound() -> None:
    if winsound is None or sys.platform != "win32":
        return
    try:
        for freq, dur in ((880, 180), (1175, 180), (1568, 300)):
            winsound.Beep(freq, dur)
    except RuntimeError:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


def notify_windows_toast(title: str, body: str) -> None:
    if sys.platform != "win32":
        return
    ps_script = r"""
$ErrorActionPreference = 'Stop'
$t = $env:HOUSING_TOAST_TITLE
$b = $env:HOUSING_TOAST_BODY
try {
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
    $escT = [System.Security.SecurityElement]::Escape($t)
    $escB = [System.Security.SecurityElement]::Escape($b)
    $xml = @"
<toast duration="long">
  <visual>
    <binding template="ToastGeneric">
      <text>$escT</text>
      <text>$escB</text>
    </binding>
  </visual>
  <audio src="ms-winsoundevent:Notification.Reminder"/>
</toast>
"@
    $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
    $doc.LoadXml($xml)
    $toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
    $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
} catch {
    # Ignore toast errors on restricted environments
}
"""
    env = os.environ.copy()
    env["HOUSING_TOAST_TITLE"] = title
    env["HOUSING_TOAST_BODY"] = body
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def send_telegram(cfg: dict, text: str) -> bool:
    token = (cfg.get("telegram_bot_token") or "").replace("\ufeff", "").strip()
    chat_id = str(cfg.get("telegram_chat_id") or "").replace("\ufeff", "").strip()
    if not token or not chat_id:
        return False

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text[:4000],
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return resp.status == 200
        except Exception as exc:
            if attempt == 0:
                time.sleep(2)
                continue
            logging.getLogger("housing_monitor").warning("Telegram send failed: %s", exc)
            return False
    return False


def format_alert_message(item: dict) -> str:
    tags_line = " | ".join(item.get("tags", []))
    snippet = item.get("description", "")[:220]
    commute = item.get("commute_text", "N/A")
    return (
        f"[{item['source']}] Score {item['score']}/100\n"
        f"{item['title']}\n"
        f"Lieu: {item['location']}\n"
        f"Trajet GAEL: {commute}\n"
        f"Prix: {item['price_text']}\n"
        f"Points: {tags_line}\n"
        f"Details: {snippet}\n"
        f"Lien: {item['url']}"
    )


def trigger_alerts(item: dict, cfg: dict, logger: logging.Logger) -> None:
    msg = format_alert_message(item)
    logger.info("NEW MATCH:\n%s", msg)
    if cfg.get("enable_sound", True):
        play_alert_sound()
    if cfg.get("enable_windows_toast", True):
        notify_windows_toast(
            f"[{item['source']}] {item['price_text']} (Score {item['score']})",
            f"{item['location']} - {item['title']}\n{item['url']}",
        )
    send_telegram(cfg, msg)


def collect_all_ranked(cfg: dict, logger: logging.Logger) -> tuple[list[dict], int]:
    """Fetch from all enabled sources, filter, and return sorted matches (best score first)."""
    sources = cfg.get("sources", {})
    cache = load_json_file(CACHE_PATH, {})
    now_ts = time.time()
    ttl = int(cfg.get("cache_ttl_seconds", 43200))
    # Prune stale cache entries
    cache = {k: v for k, v in cache.items() if (now_ts - v.get("ts", 0)) < ttl}

    raw_items: list[dict] = []
    if sources.get("crous", True):
        raw_items.extend(fetch_crous_listings(cfg, logger))
    if sources.get("lacartedescolocs", True):
        raw_items.extend(fetch_lacartedescolocs_listings(cfg, cache, logger))
    if sources.get("colocation_adulte", True):
        raw_items.extend(fetch_colocation_adulte_listings(cfg, cache, logger))
    if sources.get("toitchezmoi", True):
        raw_items.extend(fetch_toitchezmoi_listings(cfg, cache, logger))

    save_json_file(CACHE_PATH, cache)
    commute_cache = load_json_file(COMMUTE_CACHE_PATH, {})

    # Deduplicate by URL and evaluate
    seen_urls: set[str] = set()
    accepted: list[dict] = []
    for item in raw_items:
        u = item.get("url", "")
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        ok, score, tags, _ = evaluate_listing(item, cfg, commute_cache, logger)
        if ok:
            item["score"] = score
            item["tags"] = tags
            accepted.append(item)

    save_json_file(COMMUTE_CACHE_PATH, commute_cache)
    accepted.sort(
        key=lambda x: (-x["score"], x["price_eur"] if x["price_eur"] is not None else 9999.0, x["source"])
    )
    return accepted, len(seen_urls)


def run_check(cfg: dict, seen: dict, logger: logging.Logger, quiet_first_run: bool = False) -> int:
    """Scan all enabled sites once and alert on new or price-changed matches."""
    ranked, total_scanned = collect_all_ranked(cfg, logger)
    now_iso = datetime.now().isoformat(timespec="seconds")

    new_seen: dict = {}
    new_alerts: list[dict] = []

    for item in ranked:
        uid = item["uid"]
        prev = seen.get(uid)
        changed = prev is None or prev.get("price_text") != item.get("price_text")
        new_seen[uid] = {
            "source": item["source"],
            "title": item["title"],
            "location": item["location"],
            "price_text": item["price_text"],
            "score": item["score"],
            "url": item["url"],
            "first_seen": prev.get("first_seen", now_iso) if prev else now_iso,
        }
        if changed:
            new_alerts.append(item)

    if new_seen != seen:
        seen.clear()
        seen.update(new_seen)
        save_json_file(SEEN_PATH, seen)

    if quiet_first_run:
        logger.info("Seeded %d matching listings quietly (0 alerts sent).", len(ranked))
        return 0

    for item in new_alerts[:10]:
        trigger_alerts(item, cfg, logger)
        time.sleep(0.4)

    if len(new_alerts) > 10:
        summary = (
            f"Multi-Site Housing Bot: +{len(new_alerts) - 10} autres offres trouvees. "
            f"Lance show_best_now.bat pour voir le classement complet."
        )
        send_telegram(cfg, summary)

    logger.info(
        "Check OK: %d unique listings scanned, %d accepted matches, %d new alert(s).",
        total_scanned,
        len(ranked),
        len(new_alerts),
    )
    return len(new_alerts)


def print_top_report(ranked: list[dict], total_scanned: int, limit: int, send_to_telegram: bool, cfg: dict) -> None:
    top = ranked[:limit]
    lines = [
        f"=== TOP {len(top)} LOGEMENTS (sur {len(ranked)} valides / {total_scanned} scannes) ===",
        "",
    ]
    for idx, item in enumerate(top, 1):
        lines.append(
            f"{idx}. [{item['source']}] Score {item['score']}/100 | {item['price_text']} | {item['location']}\n"
            f"   Trajet GAEL: {item.get('commute_text', 'N/A')}\n"
            f"   {item['title']}\n"
            f"   Tags: {', '.join(item['tags'])}\n"
            f"   {item['url']}\n"
        )
    report = "\n".join(lines)
    print(report)

    if send_to_telegram and top:
        tg_lines = [f"TOP {min(len(top), 8)} LOGEMENTS DISPOS ({len(ranked)} valides):"]
        for idx, item in enumerate(top[:8], 1):
            tg_lines.append(
                f"{idx}) [{item['source']}] {item['score']}/100 - {item['price_text']} ({item['location']})\n"
                f"Trajet GAEL: {item.get('commute_text', 'N/A')}\n"
                f"{item['title']}\n{item['url']}"
            )
        send_telegram(cfg, "\n\n".join(tg_lines))


def setup_telegram_wizard(cfg: dict) -> None:
    print("=== Configuration Telegram Bot (Housing Monitor) ===")
    token = input("Colli Telegram Bot Token hna: ").strip()
    if not token:
        print("Token khawi — annule.")
        return

    print("\nHall l-bot jdid dyalek f Telegram w sift /start (kat-tsenna max 90s)...")
    chat_id = ""
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            url = f"https://api.telegram.org/bot{token}/getUpdates"
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for upd in reversed(data.get("result", [])):
                msg = upd.get("message") or upd.get("edited_message") or {}
                chat = msg.get("chat") or {}
                if chat.get("id"):
                    chat_id = str(chat["id"])
                    break
            if chat_id:
                break
        except Exception as exc:
            print(f"Erreur check Telegram: {exc}")
        time.sleep(3)

    if not chat_id:
        print("Ma lqitch message. T2aked bli Token shih w sifti /start l bot, men ba3d 3awed.")
        return

    cfg["telegram_bot_token"] = token
    cfg["telegram_chat_id"] = chat_id
    save_json_file(CONFIG_PATH, cfg)
    ok = send_telegram(cfg, "Housing Monitor m-connecti mezyan! Ghadi n-sift lik hna ay logement jdid (LCDC / ColocationAdulte / ToitChezMoi).")
    print(f"Safi! chat_id={chat_id} t-sajjel f config.json. Test message sent={ok}")


def acquire_single_instance_mutex():
    if sys.platform != "win32":
        return object()
    mutex_name = "Local\\MultiSiteHousingMonitorAnassMutex"
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
    if ctypes.windll.kernel32.GetLastError() == 183:
        return None
    return handle


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("housing_monitor")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-token multi-site housing finder & monitor")
    parser.add_argument("--top", type=int, metavar="N", help="Print the top N best matching listings now and exit")
    parser.add_argument("--send-top", action="store_true", help="Also send the --top summary to Telegram")
    parser.add_argument("--once", action="store_true", help="Run one check for new matches and exit")
    parser.add_argument("--seed", action="store_true", help="Record current matches without alerting")
    parser.add_argument("--test-alerts", action="store_true", help="Send a test alert")
    parser.add_argument("--setup-telegram", action="store_true", help="Interactive Telegram setup")
    args = parser.parse_args()

    cfg = load_config()
    logger = setup_logging()

    if args.setup_telegram:
        setup_telegram_wizard(cfg)
        return 0

    if args.test_alerts:
        sample = {
            "uid": "test:1",
            "source": "MultiSiteBot",
            "title": "TEST Chambre Meublee Saint-Martin-d'Heres",
            "location": "38400 Saint-Martin-d'Heres",
            "price_text": "280 €/mois",
            "score": 95,
            "tags": ["<= 300 EUR", "Proche GAEL (SMH/Gieres)", "Visa-friendly"],
            "description": "Test notification multi-sites (0 tokens).",
            "url": "https://www.lacartedescolocs.fr/colocations/fr/auvergne-rhone-alpes/saint-martin-d-heres",
        }
        trigger_alerts(sample, cfg, logger)
        return 0

    if args.top is not None:
        ranked, total_scanned = collect_all_ranked(cfg, logger)
        print_top_report(ranked, total_scanned, args.top, args.send_top, cfg)
        return 0

    if args.seed:
        seen = load_json_file(SEEN_PATH, {})
        run_check(cfg, seen, logger, quiet_first_run=True)
        return 0

    if args.once:
        seen = load_json_file(SEEN_PATH, {})
        run_check(cfg, seen, logger)
        return 0

    mutex = acquire_single_instance_mutex()
    if mutex is None:
        logger.info("Another instance of housing_monitor is already running. Exiting.")
        return 0

    logger.info(
        "Multi-site housing monitor started (0 AI tokens). Room <= %s EUR, Studio <= %s EUR, interval ~%ss.",
        cfg["max_room_budget_eur"],
        cfg["max_studio_budget_eur"],
        cfg["check_interval_seconds"],
    )
    seen = load_json_file(SEEN_PATH, {})
    while True:
        try:
            cfg = load_config()
            run_check(cfg, seen, logger)
        except Exception as exc:
            logger.exception("Unexpected error during check: %s", exc)
        base_wait = max(60, int(cfg.get("check_interval_seconds", 300)))
        jitter = max(0, int(cfg.get("jitter_seconds", 30)))
        time.sleep(max(60, base_wait + random.randint(-jitter, jitter)))


if __name__ == "__main__":
    raise SystemExit(main())
