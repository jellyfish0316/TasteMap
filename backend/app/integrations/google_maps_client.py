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


@dataclass(frozen=True)
class GoogleMapsPlace:
    name: str
    source_url: str
    resolved_url: str


def parse_single_place_url(url: str) -> GoogleMapsPlace:
    """Resolve a Maps share URL and return the visible place name.

    Works offline for the common `/maps/place/<name>/...` and query-string
    formats. For short links or name-less URLs, it falls back to fetching the
    public page title.
    """
    resolved_url, page_html = _resolve_url(url)
    name = _place_name_from_url(resolved_url)
    if not name and page_html:
        name = _place_name_from_html(page_html)
    if not name:
        page_html = _fetch_page(resolved_url)
        name = _place_name_from_html(page_html)
    if not name:
        raise ParseError("Could not find a Google Maps place name from this URL.")
    return GoogleMapsPlace(name=name, source_url=url, resolved_url=resolved_url)


def _resolve_url(url: str) -> tuple[str, str | None]:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    is_short = host == "maps.app.goo.gl" or (
        host == "goo.gl" and parsed.path.startswith("/maps")
    )
    if not is_short:
        return url, None

    try:
        response = httpx.get(url, follow_redirects=True, timeout=15)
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


def _fetch_page(url: str) -> str:
    try:
        response = httpx.get(url, follow_redirects=True, timeout=15)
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
    return _normalize_spaces(title)


def _normalize_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()
