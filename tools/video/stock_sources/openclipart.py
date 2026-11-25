"""Openclipart adapter (keyless, CC0 vector clipart).

Openclipart's public v1 JSON API is no longer dependable (the documented
endpoint now returns HTML), so this adapter parses the public search page.
Each result gives us a clip id, slug, alt text, and a 200px preview; the
raster ``/image/800px/<id>`` endpoint gives us a PNG suitable for the
corpus. The original SVG URL is retained in ``extra`` for provenance.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import quote, urljoin

from .base import Candidate, SearchFilters


_SEARCH_URL = "https://openclipart.org/search/"
_IMAGE_BASE = "https://openclipart.org"
# Openclipart's search page only server-renders the gallery for browser-like
# Accept headers; a plain text/html request returns the shell without results.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_SEARCH_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
_DOWNLOAD_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "image/avif,image/webp,image/jpeg,image/png,*/*;q=0.8",
}

_ARTWORK_RE = re.compile(
    r'<div class="artwork">\s*'
    r'<a href="(?P<href>/detail/(?P<id>\d+)/[^"]+)">\s*'
    r'<picture[^>]*>.*?'
    r'<img[^>]*src="(?P<thumb>[^"]+)"[^>]*alt="(?P<alt>[^"]*)"',
    re.DOTALL,
)


class OpenclipartSource:
    """Adapter for Openclipart raster previews (no API key)."""

    name = "openclipart"
    display_name = "Openclipart"
    provider = "openclipart"
    priority = 43
    install_instructions = (
        "No setup required. Openclipart search pages are public and all "
        "clipart is CC0. Images are downloaded as 800px PNG previews; the "
        "original SVG URL is recorded in candidate metadata."
    )
    supports = {"video": False, "image": True}

    def is_available(self) -> bool:
        return True

    def search(self, query: str, filters: SearchFilters) -> list[Candidate]:
        import requests  # lazy

        kind = (filters.kind or "video").lower()
        if kind not in ("image", "any"):
            return []

        r = requests.get(
            _SEARCH_URL,
            params={"query": query, "p": max(1, filters.page)},
            headers=_SEARCH_HEADERS,
            timeout=30,
        )
        r.raise_for_status()
        return parse_search_page(r.text, filters.per_page)

    def download(self, candidate: Candidate, out_path: Path) -> Path:
        import requests  # lazy

        if not candidate.download_url:
            raise ValueError(f"Candidate {candidate.clip_id} has no download_url")

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        last_error: Exception | None = None
        for attempt in range(3):
            try:
                with requests.get(
                    candidate.download_url,
                    stream=True,
                    timeout=180,
                    headers=_DOWNLOAD_HEADERS,
                ) as r:
                    if r.status_code in (429, 503) and attempt < 2:
                        raise requests.HTTPError(f"{r.status_code} throttled")
                    r.raise_for_status()
                    with open(out_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1 << 16):
                            if chunk:
                                f.write(chunk)
                return out_path
            except Exception as exc:  # noqa: BLE001 - retried then re-raised
                last_error = exc
                if attempt < 2:
                    time.sleep(0.5 * (2 ** attempt))
        raise last_error if last_error else RuntimeError("download failed")


def parse_search_page(html: str, limit: int) -> list[Candidate]:
    """Parse Openclipart's public search HTML into image candidates."""
    out: list[Candidate] = []
    seen: set[str] = set()
    for match in _ARTWORK_RE.finditer(html or ""):
        clip_id = match.group("id")
        if clip_id in seen:
            continue
        seen.add(clip_id)

        href = match.group("href")
        slug = href.rsplit("/", 1)[-1] or clip_id
        title = _clean_alt(match.group("alt")) or slug.replace("-", " ")
        preview = urljoin(_IMAGE_BASE, match.group("thumb"))
        download_url = f"{_IMAGE_BASE}/image/800px/{clip_id}"
        svg_url = f"{_IMAGE_BASE}/download/{clip_id}/{quote(slug, safe='')}.svg"

        out.append(
            Candidate(
                source=OpenclipartSource.name,
                source_id=clip_id,
                source_url=urljoin(_IMAGE_BASE, href),
                download_url=download_url,
                kind="image",
                width=800,
                height=800,
                duration=0.0,
                creator="Openclipart contributors",
                license="CC0 1.0",
                source_tags=title[:500],
                thumbnail_url=preview,
                extra={"svg_url": svg_url, "slug": slug},
            )
        )
        if len(out) >= max(1, limit):
            break
    return out


def _clean_alt(value: str) -> str:
    return (value or "").strip()


__all__ = ["OpenclipartSource", "parse_search_page"]
