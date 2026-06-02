"""Google Maps parser — OWNER: <google maps engineer>.

Supports: single Place share URL, public List (saved-places) share URL.
SPECIAL CASE: places here are already explicit, so this parser sets
`uses_llm = False` and builds ExtractedPlace items deterministically — NO LLM.

Your job: implement `fetch()` to read the visible place(s) from the URL/page, then
the overridden `extract()` maps each one to an ExtractedPlace (name + address/region
hint). The shared Place Matching step still resolves each to a google_place_id.

What to fill in `fetch()`:
  - place: parse the Maps URL (and/or follow redirects on shortened maps.app.goo.gl
           links) to get the place name; emit a single ContentSegment with the name.
  - list:  read the publicly visible places on the list page; emit one
           ContentSegment per place (text = name, optionally address). Set
           suggested_collection_name to the list's title.

Note: there is no clean official API for a user's saved lists; design around a
PUBLIC / shared list URL whose places are visible on the page.

You may use app/integrations/google_maps_client.py for URL parsing helpers.
"""
from __future__ import annotations

import re

from app.core.errors import ParseError
from app.integrations.base import (
    ContentSegment,
    ExtractedPlace,
    ParseResult,
    SourceContent,
    SourceParser,
)
from app.integrations.google_maps_client import (
    extract_google_maps_urls,
    is_google_maps_list_url,
    parse_batch_place_urls,
    parse_public_list_url,
    parse_single_place_url,
)


class GoogleMapsParser(SourceParser):
    platform = "google_maps"
    uses_llm = False  # places are explicit; no AI extraction needed
    url_patterns = [
        r"google\.[a-z.]+/maps",
        r"maps\.app\.goo\.gl/",
        r"goo\.gl/maps/",
    ]

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        urls = extract_google_maps_urls(url)
        if len(urls) > 1:
            return "batch"
        # A shared saved-list URL contains a list token; otherwise treat as a place.
        if is_google_maps_list_url(urls[0] if urls else url):
            return "list"
        return "place"

    def fetch(self, url: str) -> list[SourceContent]:
        # place -> [one SourceContent with a single segment (the place name)]
        # list  -> [one SourceContent with one segment PER place on the list]
        #          (no LLM here, so one content with many segments is fine)
        source_type = self.detect_source_type(url)
        if source_type == "batch":
            places = parse_batch_place_urls(url)
            return [
                SourceContent(
                    platform=self.platform,
                    source_url=url,
                    source_type="batch",
                    title="Google Maps batch import",
                    text="\n".join(place.name for place in places),
                    segments=[
                        ContentSegment(text=place.name, source_url=place.resolved_url)
                        for place in places
                    ],
                    suggested_collection_name="Google Maps batch import",
                    raw={"count": len(places)},
                )
            ]

        if source_type == "list":
            return self._fetch_list(url)

        try:
            place = parse_single_place_url(url)
        except ParseError as exc:
            # Short links can only be recognized as lists after following the
            # redirect. If the single-place parser discovers that, try the
            # best-effort public-list parser instead.
            if "Google Maps list import" not in str(exc):
                raise
            return self._fetch_list(url)

        return [
            SourceContent(
                platform=self.platform,
                source_url=place.source_url,
                source_type="place",
                title=place.name,
                text=place.name,
                segments=[ContentSegment(text=place.name, source_url=place.resolved_url)],
                suggested_collection_name=place.name,
                raw={"resolved_url": place.resolved_url},
            )
        ]

    def _fetch_list(self, url: str) -> list[SourceContent]:
        google_list = parse_public_list_url(url)
        title = google_list.title or "Google Maps list import"
        return [
            SourceContent(
                platform=self.platform,
                source_url=google_list.source_url,
                source_type="list",
                title=title,
                text="\n".join(place.name for place in google_list.places),
                segments=[
                    ContentSegment(text=place.name, source_url=place.resolved_url)
                    for place in google_list.places
                ],
                suggested_collection_name=title,
                raw={
                    "resolved_url": google_list.resolved_url,
                    "count": len(google_list.places),
                },
            )
        ]

    def parse(self, url: str) -> ParseResult:
        """Parse and report the resolved source_type from fetched content.

        Short Google Maps links do not reveal whether they point to a place or a
        list until after redirect resolution, so the base implementation's
        pre-fetch `detect_source_type(url)` is not enough for this parser.
        """
        units = self.fetch(url)
        places: list[ExtractedPlace] = []
        failed = 0
        for unit in units:
            try:
                places.extend(self.extract(unit))
            except ParseError:
                failed += 1
        first = units[0] if units else None
        return ParseResult(
            platform=self.platform,
            source_url=url,
            source_type=first.source_type if first else self.detect_source_type(url),
            author=first.author if first else None,
            title=first.title if first else None,
            suggested_collection_name=first.suggested_collection_name if first else None,
            places=places,
            units_total=len(units),
            units_failed=failed,
        )

    def extract(self, content: SourceContent) -> list[ExtractedPlace]:
        """Deterministic mapping — each fetched place becomes one ExtractedPlace."""
        segments = content.segments or [ContentSegment(text=content.text)]
        places: list[ExtractedPlace] = []
        for seg in segments:
            name = seg.text.strip()
            if not name:
                continue
            places.append(
                ExtractedPlace(
                    name=name,
                    source_url=seg.source_url or content.source_url,
                    confidence=1.0,  # the user explicitly chose this place
                )
            )
        return places
