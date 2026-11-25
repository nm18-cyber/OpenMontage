"""iNaturalist observation-photo adapter (keyless, CC-licensed).

iNaturalist exposes a public REST API for observations and their photos.
We search observations with user-applied photo licences that are safe for
an edited video (CC0 / CC BY / CC BY-SA by default), then normalise each
photo into an image `Candidate`.

The API returns a small ``square.jpg`` preview URL. We upgrade it to the
matching ``original.*`` object on iNaturalist's open-data S3 bucket so the
corpus gets full-resolution material. Metadata retains the observer, the
photo licence, and the observation URL for attribution.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

from .base import Candidate, SearchFilters


_SEARCH_URL = "https://api.inaturalist.org/v1/observations"
_USER_AGENT = "OpenMontage/0.1 (keyless stock source adapter)"
_DEFAULT_LICENSES = "cc0,cc-by,cc-by-sa"
_SQUARE_SUFFIX = re.compile(r"/square\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
_DOWNLOAD_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "image/avif,image/webp,image/jpeg,image/png,*/*;q=0.8",
}


class INaturalistSource:
    """Adapter for iNaturalist observation photos (no API key)."""

    name = "inaturalist"
    display_name = "iNaturalist"
    provider = "inaturalist"
    priority = 41
    install_instructions = (
        "No setup required. iNaturalist observation photos are available "
        "without an API key. Set INATURALIST_PHOTO_LICENSE to override the "
        "default CC0/CC BY/CC BY-SA filter."
    )
    supports = {"video": False, "image": True}

    def is_available(self) -> bool:
        return True

    def search(self, query: str, filters: SearchFilters) -> list[Candidate]:
        import requests  # lazy

        kind = (filters.kind or "video").lower()
        if kind not in ("image", "any"):
            return []

        params: dict[str, Any] = {
            "q": query,
            "photo_license": _photo_licenses(),
            "has[]": "photos",
            "per_page": max(1, min(filters.per_page, 200)),
            "page": max(1, filters.page),
            "order_by": "created_at",
            "order": "desc",
        }
        r = requests.get(
            _SEARCH_URL,
            params=params,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            timeout=30,
        )
        r.raise_for_status()
        observations = (r.json() or {}).get("results") or []

        out: list[Candidate] = []
        for observation in observations:
            for photo in observation.get("photos") or []:
                cand = _photo_to_candidate(observation, photo, filters)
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


def _photo_licenses() -> str:
    return (os.environ.get("INATURALIST_PHOTO_LICENSE") or _DEFAULT_LICENSES).strip()


def upgrade_photo_url(url: str) -> str:
    """Return the full-resolution URL for an iNaturalist photo preview."""
    if not url:
        return ""
    return _SQUARE_SUFFIX.sub(lambda m: f"/original.{m.group(1).lower()}", url)


def _license_label(code: str) -> str:
    code = (code or "").strip().lower()
    labels = {
        "cc0": "CC0 1.0",
        "cc-by": "CC BY (iNaturalist)",
        "cc-by-sa": "CC BY-SA (iNaturalist)",
    }
    return labels.get(code, code or "Unknown")


def _photo_to_candidate(
    observation: dict[str, Any],
    photo: dict[str, Any],
    filters: SearchFilters,
) -> Candidate | None:
    if not isinstance(photo, dict):
        return None

    preview_url = str(photo.get("url") or "").strip()
    download_url = upgrade_photo_url(preview_url)
    if not download_url:
        return None

    dims = photo.get("original_dimensions") or {}
    width = int(dims.get("width") or 0) if isinstance(dims, dict) else 0
    height = int(dims.get("height") or 0) if isinstance(dims, dict) else 0
    if filters.min_width is not None and width and width < filters.min_width:
        return None
    if filters.orientation and width and height:
        ratio = width / height
        wanted = filters.orientation.lower()
        if wanted == "landscape" and ratio <= 1.0:
            return None
        if wanted == "portrait" and ratio >= 1.0:
            return None
        if wanted == "square" and not (0.85 <= ratio <= 1.15):
            return None

    photo_id = str(photo.get("id") or "")
    obs_id = str(observation.get("id") or "")
    if not photo_id:
        return None

    taxon = observation.get("taxon") or {}
    title = str(observation.get("species_guess") or taxon.get("name") or "").strip()
    description = str(observation.get("description") or "").strip()
    place = str(observation.get("place_guess") or "").strip()
    tags = " ".join(str(t) for t in (observation.get("tags") or []) if t)
    source_tags = " ".join(
        part for part in (title, description, place, tags) if part
    ).strip()[:500]

    user = observation.get("user") or {}
    creator = str(photo.get("attribution") or user.get("name") or user.get("login") or "").strip()
    license_code = str(photo.get("license_code") or observation.get("license_code") or "")

    return Candidate(
        source=INaturalistSource.name,
        source_id=photo_id,
        source_url=str(observation.get("uri") or "").strip(),
        download_url=download_url,
        kind="image",
        width=width,
        height=height,
        duration=0.0,
        creator=creator,
        license=_license_label(license_code),
        source_tags=source_tags,
        thumbnail_url=preview_url,
        extra={
            "observation_id": obs_id,
            "license_code": license_code,
            "quality_grade": observation.get("quality_grade"),
            "observed_on": observation.get("observed_on"),
        },
    )


__all__ = ["INaturalistSource", "upgrade_photo_url"]
