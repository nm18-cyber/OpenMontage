"""GBIF occurrence-media adapter (keyless, openly licensed).

GBIF's Occurrence API indexes millions of specimen and observation records,
many with attached StillImage media. We restrict the server-side query to
mediaType=StillImage and to open licences (CC0 / CC BY / CC BY-SA by
default) so returned candidates are usable in a real edit.

GBIF does not expose image dimensions in the search response, so width and
height are left at zero and the corpus builder probes them after download.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .base import Candidate, SearchFilters


_SEARCH_URL = "https://api.gbif.org/v1/occurrence/search"
_USER_AGENT = "OpenMontage/0.1 (keyless stock source adapter)"
_DEFAULT_LICENSES = "CC0_1_0,CC_BY_4_0"
_DOWNLOAD_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "image/avif,image/webp,image/jpeg,image/png,*/*;q=0.8",
}


class GBIFSource:
    """Adapter for GBIF occurrence images (no API key)."""

    name = "gbif"
    display_name = "GBIF"
    provider = "gbif"
    priority = 42
    install_instructions = (
        "No setup required. GBIF still images are available without an API "
        "key. Set GBIF_LICENSES to override the default open-licence filter."
    )
    supports = {"video": False, "image": True}

    def is_available(self) -> bool:
        return True

    def search(self, query: str, filters: SearchFilters) -> list[Candidate]:
        import requests  # lazy

        kind = (filters.kind or "video").lower()
        if kind not in ("image", "any"):
            return []

        per_page = max(1, min(filters.per_page, 100))
        params: dict[str, Any] = {
            "q": query,
            "mediaType": "StillImage",
            "license": _licenses().split(","),
            "limit": per_page,
            "offset": max(0, (max(1, filters.page) - 1) * per_page),
        }
        r = requests.get(
            _SEARCH_URL,
            params=params,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            timeout=30,
        )
        r.raise_for_status()
        results = (r.json() or {}).get("results") or []

        out: list[Candidate] = []
        for occurrence in results:
            for index, media in enumerate(occurrence.get("media") or []):
                cand = _media_to_candidate(occurrence, media, index, filters)
                if cand is not None:
                    out.append(cand)
        return out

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


def _licenses() -> str:
    return (os.environ.get("GBIF_LICENSES") or _DEFAULT_LICENSES).strip()


def normalize_license(raw: str) -> str:
    """Convert a GBIF license URL/code into a short human label."""
    value = (raw or "").strip()
    lowered = value.lower()
    if "creativecommons.org/publicdomain/zero" in lowered or lowered.startswith("cc0"):
        return "CC0 1.0"
    if "creativecommons.org/licenses/by-sa" in lowered or "CC_BY_SA" in value:
        return "CC BY-SA 4.0"
    if "creativecommons.org/licenses/by/" in lowered or "CC_BY" in value:
        return "CC BY 4.0"
    return value or "Unknown"


def _media_to_candidate(
    occurrence: dict[str, Any],
    media: dict[str, Any],
    index: int,
    filters: SearchFilters,
) -> Candidate | None:
    if not isinstance(media, dict):
        return None

    media_type = str(media.get("type") or "").strip().lower()
    if media_type and media_type != "stillimage":
        return None

    download_url = str(media.get("identifier") or "").strip()
    if not download_url.lower().startswith(("http://", "https://")):
        return None

    key = str(occurrence.get("key") or occurrence.get("gbifID") or "")
    if not key:
        return None

    title = str(media.get("title") or "").strip()
    scientific_name = str(
        occurrence.get("scientificName") or occurrence.get("species") or ""
    ).strip()
    dataset = str(occurrence.get("datasetTitle") or "").strip()
    country = str(occurrence.get("country") or "").strip()
    source_tags = " ".join(
        part for part in (title, scientific_name, dataset, country) if part
    ).strip()[:500]

    creator = str(
        media.get("rightsHolder") or occurrence.get("recordedBy") or ""
    ).strip()
    license_label = normalize_license(
        str(media.get("license") or occurrence.get("license") or "")
    )

    return Candidate(
        source=GBIFSource.name,
        source_id=f"{key}_{index}",
        source_url=f"https://www.gbif.org/occurrence/{quote(str(key), safe='')}",
        download_url=download_url,
        kind="image",
        width=0,
        height=0,
        duration=0.0,
        creator=creator,
        license=license_label,
        source_tags=source_tags,
        thumbnail_url=str(media.get("thumbnail") or download_url),
        extra={
            "dataset_key": occurrence.get("datasetKey"),
            "basis_of_record": occurrence.get("basisOfRecord"),
            "occurrence_id": occurrence.get("occurrenceID"),
        },
    )


__all__ = ["GBIFSource", "normalize_license"]
