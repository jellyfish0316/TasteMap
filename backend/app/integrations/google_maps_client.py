"""Helpers for reading public Google Maps share URLs.

This module intentionally does not call the Places API. The parser only needs a
human-readable place name from a Maps URL; the shared matching layer later turns
that name into a stable google_place_id.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.core.errors import ParseError

_TITLE_SUFFIXES = (
    " - Google Maps",
)
_GENERIC_TITLES = {"Google Maps"}
_MAPS_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:google\.[^\s\"'<>]+/maps|maps\.app\.goo\.gl|goo\.gl/maps)"
    r"[^\s`\"'<>]*",
    re.IGNORECASE,
)
# Google drops bot-like connections (no/default UA) on share links, surfacing as
# "Server disconnected without sending a response". Send a real browser UA.
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}


@dataclass(frozen=True)
class GoogleMapsPlace:
    name: str
    source_url: str
    resolved_url: str


@dataclass(frozen=True)
class GoogleMapsList:
    title: str | None
    source_url: str
    resolved_url: str
    places: list[GoogleMapsPlace]


def extract_google_maps_urls(text: str) -> list[str]:
    """Return Google Maps URLs found in free-form text, preserving order."""
    urls: list[str] = []
    seen: set[str] = set()
    for match in _MAPS_URL_RE.finditer(text):
        url = match.group(0).rstrip(".,);]")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def parse_single_place_url(url: str) -> GoogleMapsPlace:
    """Resolve a Maps share URL and return the visible place name.

    Works offline for the common `/maps/place/<name>/...` and query-string
    formats. For short links or name-less URLs, it falls back to fetching the
    public page title.
    """
    resolved_url, page_html = _resolve_url(url)
    if is_google_maps_list_url(resolved_url):
        raise ParseError("Google Maps list import is not implemented yet; use a single place URL.")

    name = _place_name_from_url(resolved_url)
    if not name and page_html:
        name = _place_name_from_html(page_html)
    if not name:
        page_html = _fetch_page(resolved_url)
        name = _place_name_from_html(page_html)
    if not name:
        # Newer maps.app.goo.gl links are JS "DurableDeepLink" interstitials with
        # no name in the static HTML — let a browser resolve the real maps URL.
        from app.integrations.google_maps_browser_client import resolve_rendered_url

        target = resolve_rendered_url(url)
        if is_google_maps_list_url(target.url):
            raise ParseError("Google Maps list import is not implemented yet; use a single place URL.")
        resolved_url = target.url
        name = _place_name_from_url(target.url) or _clean_title(target.title or "")
    if not name:
        raise ParseError("Could not find a Google Maps place name from this URL.")
    return GoogleMapsPlace(name=name, source_url=url, resolved_url=resolved_url)


def parse_batch_place_urls(text: str) -> list[GoogleMapsPlace]:
    """Parse multiple Google Maps place URLs pasted into one import box."""
    places: list[GoogleMapsPlace] = []
    failures: list[str] = []
    for url in extract_google_maps_urls(text):
        try:
            if is_google_maps_list_url(url):
                failures.append(url)
                continue
            places.append(parse_single_place_url(url))
        except ParseError:
            failures.append(url)
    if not places:
        raise ParseError("No valid Google Maps place URLs found in this batch.")
    return places


def parse_public_list_url(url: str) -> GoogleMapsList:
    """Best-effort parser for publicly visible Google Maps list pages.

    Google does not expose a clean public saved-list API, so this only extracts
    place URLs that are visible in the fetched HTML/script payload.
    """
    resolved_url, page_html = _resolve_url(url)
    if not page_html:
        page_html = _fetch_page(resolved_url)

    title = _place_name_from_html(page_html)
    places: list[GoogleMapsPlace] = []
    seen_names: set[str] = set()
    for place_url in _extract_place_urls_from_html(page_html):
        try:
            place = parse_single_place_url(place_url)
        except ParseError:
            continue
        if place.name in seen_names:
            continue
        seen_names.add(place.name)
        places.append(place)

    if not places:
        from app.integrations.google_maps_browser_client import parse_rendered_list_url

        rendered_list = parse_rendered_list_url(resolved_url)
        title = title or rendered_list.title
        for rendered_place in rendered_list.places:
            if rendered_place.name in seen_names:
                continue
            seen_names.add(rendered_place.name)
            places.append(
                GoogleMapsPlace(
                    name=rendered_place.name,
                    source_url=rendered_place.url or url,
                    resolved_url=rendered_place.url or resolved_url,
                )
            )

    if not places:
        raise ParseError("Could not find visible places in this Google Maps list URL.")
    return GoogleMapsList(title=title, source_url=url, resolved_url=resolved_url, places=places)


def is_google_maps_list_url(url: str) -> bool:
    """Best-effort detection for shared Google Maps saved-list URLs."""
    parsed = urlparse(url)
    if re.search(r"/maps/.*list", url) or "shortlink=list" in url:
        return True
    # Shared list short links often resolve to /maps/@/data=...!11m2!... rather
    # than a /maps/place/... URL. Treat that as a list, not a valid place.
    return parsed.path.startswith("/maps/@") and "!11m2" in url


def _resolve_url(url: str) -> tuple[str, str | None]:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    is_short = host == "maps.app.goo.gl" or (
        host == "goo.gl" and parsed.path.startswith("/maps")
    )
    if not is_short:
        return url, None

    try:
        response = httpx.get(url, follow_redirects=True, timeout=15, headers=_BROWSER_HEADERS)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ParseError(f"Could not resolve Google Maps short link: {exc}") from exc
    return str(response.url), response.text


def _place_name_from_url(url: str) -> str | None:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    for key in ("query", "q"):
        value = _first_query_value(query, key)
        if value:
            return _clean_place_name(value)

    place_match = re.search(r"/maps/place/([^/@?]+)", parsed.path)
    if place_match:
        return _clean_place_name(place_match.group(1))

    # Some share URLs are encoded inside a `url=` parameter.
    nested = _first_query_value(query, "url")
    if nested and nested != url:
        return _place_name_from_url(nested)

    return None


def _place_name_from_html(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    og_title = soup.find("meta", property="og:title")
    if og_title:
        content = og_title.get("content")
        if content:
            return _clean_title(content)

    if soup.title and soup.title.string:
        return _clean_title(soup.title.string)

    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if title_match:
        return _clean_title(title_match.group(1))

    return None


def _extract_place_urls_from_html(html: str) -> list[str]:
    decoded = unescape(html)
    for _ in range(2):
        decoded = unquote(decoded)
    decoded = decoded.replace("\\u0026", "&").replace("\\/", "/")

    urls: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"https://www\.google\.com/maps/place/[^\"'<>\\]+", decoded):
        url = match.group(0).rstrip(".,);]")
        if url not in seen:
            seen.add(url)
            urls.append(url)

    for match in re.finditer(r"/maps/place/[^\"'<>\\]+", decoded):
        url = f"https://www.google.com{match.group(0).rstrip('.,);]')}"
        if url not in seen:
            seen.add(url)
            urls.append(url)

    return urls


def _fetch_page(url: str) -> str:
    try:
        response = httpx.get(url, follow_redirects=True, timeout=15, headers=_BROWSER_HEADERS)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ParseError(f"Could not fetch Google Maps page: {exc}") from exc
    return response.text


def _first_query_value(query: dict[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    if not values:
        return None
    value = values[0].strip()
    return value or None


def _clean_place_name(value: str) -> str:
    decoded = unquote(value).replace("+", " ")
    return _normalize_spaces(decoded)


def _clean_title(value: str) -> str:
    title = unescape(value).strip()
    for suffix in _TITLE_SUFFIXES:
        if title.endswith(suffix):
            title = title[: -len(suffix)]
            break
    title = _normalize_spaces(title)
    if title in _GENERIC_TITLES:
        return ""
    return title


def _normalize_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()
