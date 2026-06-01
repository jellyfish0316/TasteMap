"""Browser-rendered Google Maps helpers.

Google Maps saved lists are rendered client-side, so the static HTML fetched by
httpx often does not contain any place rows. This module uses Playwright as a
best-effort fallback for public/shared list URLs.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import ParseError


@dataclass(frozen=True)
class RenderedPlace:
    name: str
    url: str | None = None


@dataclass(frozen=True)
class RenderedList:
    title: str | None
    places: list[RenderedPlace]


@dataclass(frozen=True)
class RenderedTarget:
    url: str
    title: str | None


def resolve_rendered_url(url: str) -> RenderedTarget:
    """Open a Google Maps deep link in a browser and return where it lands.

    Newer ``maps.app.goo.gl`` share links serve a JS "DurableDeepLink"
    interstitial (no HTTP redirect, no place name in the static HTML); only a
    real browser resolves them to the underlying ``/maps/place/...`` URL.
    """
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ParseError(
            "Google Maps link resolution needs Playwright. Install it with "
            "`pip install -e '.[dev]'` and `python -m playwright install chromium`."
        ) from exc

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(locale="zh-TW")
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            try:
                page.wait_for_url("**/maps/**", timeout=20_000)
            except PlaywrightTimeoutError:
                pass
            final_url = page.url
            title = _safe_title(page)
            browser.close()
            return RenderedTarget(url=final_url, title=title)
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"Could not resolve Google Maps link with Playwright: {exc}") from exc


def parse_rendered_list_url(url: str, *, max_scrolls: int = 10) -> RenderedList:
    """Open a public Google Maps list URL and collect rendered place rows."""
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ParseError(
            "Google Maps list import needs Playwright. Install it with "
            "`pip install -e '.[dev]'` and `python -m playwright install chromium`."
        ) from exc

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(locale="zh-TW")
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            try:
                page.wait_for_load_state("networkidle", timeout=15_000)
            except PlaywrightTimeoutError:
                pass

            places = _collect_places(page)
            for _ in range(max_scrolls):
                before = len(places)
                _scroll_results_panel(page)
                page.wait_for_timeout(1_200)
                places = _merge_places(places, _collect_places(page))
                if len(places) == before:
                    break

            title = _safe_title(page)
            browser.close()
            if not places:
                raise ParseError("Could not find rendered places in this Google Maps list URL.")
            return RenderedList(title=title, places=places)
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"Could not render Google Maps list with Playwright: {exc}") from exc


def _collect_places(page) -> list[RenderedPlace]:
    places: list[RenderedPlace] = []

    anchors = page.locator('a[href*="/maps/place/"]')
    for i in range(anchors.count()):
        anchor = anchors.nth(i)
        name = _clean_name(_safe_attr(anchor, "aria-label") or _safe_text(anchor))
        href = _safe_attr(anchor, "href")
        if name:
            places.append(RenderedPlace(name=name, url=href))

    rows = page.locator("button.SMP2wb, div[role='feed'] button")
    for i in range(rows.count()):
        row = rows.nth(i)
        headline = row.locator(".fontHeadlineSmall").first
        name = _clean_name(_safe_text(headline) or _safe_attr(row, "aria-label") or _safe_text(row))
        if name:
            places.append(RenderedPlace(name=name))

    return _merge_places([], places)


def _scroll_results_panel(page) -> None:
    feed = page.locator("div[role='feed']").first
    try:
        feed.evaluate("(element) => element.scrollBy(0, element.scrollHeight)")
    except Exception:
        page.mouse.wheel(0, 1800)


def _merge_places(existing: list[RenderedPlace], incoming: list[RenderedPlace]) -> list[RenderedPlace]:
    by_name: dict[str, RenderedPlace] = {place.name: place for place in existing}
    for place in incoming:
        current = by_name.get(place.name)
        if current is None or (not current.url and place.url):
            by_name[place.name] = place
    return list(by_name.values())


def _safe_attr(locator, name: str) -> str | None:
    try:
        return locator.get_attribute(name, timeout=1_000)
    except Exception:
        return None


def _safe_text(locator) -> str | None:
    try:
        return locator.text_content(timeout=1_000)
    except Exception:
        return None


def _safe_title(page) -> str | None:
    try:
        title = page.title()
    except Exception:
        return None
    title = title.replace(" - Google Maps", "").strip()
    return title or None


def _clean_name(value: str | None) -> str:
    if not value:
        return ""
    first_line = value.splitlines()[0]
    return " ".join(first_line.split()).strip()
