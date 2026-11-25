"""OpenStreetMap / CARTO static-map tile adapter (keyless).

This adapter turns a place query into a small set of map-image candidates:

1. Geocode the query with Nominatim (public, no key, 1 req/sec policy).
2. Convert the resulting latitude/longitude into XYZ tile coordinates.
3. Return raster tiles from CARTO's free basemaps (or, when explicitly
   selected, the OpenStreetMap tile server).

It is intended for illustrative locators and map inserts, not bulk tile
harvesting. The default style is CARTO Positron; ``OSM_CARTO_STYLE`` can
select another curated style, and ``OSM_CARTO_ZOOM`` sets the centre zoom.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any

from .base import Candidate, SearchFilters


_GEOCODE_URL = "https://nominatim.openstreetmap.org/search"
_USER_AGENT = "OpenMontage/0.1 (keyless static map tiles; limited use)"
_DOWNLOAD_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "image/png,image/*;q=0.8,*/*;q=0.5",
}

_STYLES: dict[str, dict[str, str]] = {
    "light_all": {
        "url_template": "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
        "license": "Map data: (c) OpenStreetMap contributors (ODbL); tiles: (c) CARTO (CC BY 3.0)",
    },
    "dark_all": {
        "url_template": "https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png",
        "license": "Map data: (c) OpenStreetMap contributors (ODbL); tiles: (c) CARTO (CC BY 3.0)",
    },
    "voyager": {
        "url_template": "https://a.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png",
        "license": "Map data: (c) OpenStreetMap contributors (ODbL); tiles: (c) CARTO (CC BY 3.0)",
    },
    "osm": {
        "url_template": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "license": "(c) OpenStreetMap contributors (ODbL)",
    },
}

# Nominatim's usage policy asks for no more than one request per second.
_last_geocode_at = 0.0
_last_tile_at = 0.0


class OSMCartoSource:
    """Adapter for Nominatim geocoding + static map tiles (no API key)."""

    name = "osm_carto"
    display_name = "OpenStreetMap / CARTO"
    provider = "osm_carto"
    priority = 44
    install_instructions = (
        "No setup required. Uses Nominatim geocoding and CARTO raster "
        "basemap tiles. Set OSM_CARTO_STYLE to light_all, dark_all, voyager, "
        "or osm and OSM_CARTO_ZOOM (default 13) to change the look. Tile use "
        "is intentionally rate-limited."
    )
    supports = {"video": False, "image": True}

    def is_available(self) -> bool:
        return True

    def search(self, query: str, filters: SearchFilters) -> list[Candidate]:
        import requests  # lazy

        kind = (filters.kind or "video").lower()
        if kind not in ("image", "any"):
            return []

        style_name = _style_name()
        style = _STYLES[style_name]
        place = _geocode(query)
        if place is None:
            return []

        lat = float(place.get("lat") or 0.0)
        lon = float(place.get("lon") or 0.0)
        display_name = str(place.get("display_name") or query).strip()
        place_url = str(place.get("osm_type") and place.get("osm_id") and
                        f"https://www.openstreetmap.org/{place['osm_type']}/{place['osm_id']}"
                        or f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}")

        centre_zoom = _zoom()
        zooms = [max(0, min(19, centre_zoom + delta)) for delta in (0, -1, 1, -2, 2)]
        out: list[Candidate] = []
        seen: set[tuple[int, int, int]] = set()
        for z in zooms:
            x, y = lat_lon_to_tile(lat, lon, z)
            if (z, x, y) in seen:
                continue
            seen.add((z, x, y))
            download_url = style["url_template"].format(z=z, x=x, y=y)
            out.append(
                Candidate(
                    source=OSMCartoSource.name,
                    source_id=f"{style_name}_{z}_{x}_{y}",
                    source_url=place_url,
                    download_url=download_url,
                    kind="image",
                    width=256,
                    height=256,
                    duration=0.0,
                    creator="OpenStreetMap contributors / CARTO",
                    license=style["license"],
                    source_tags=f"{query} {display_name} map location".strip()[:500],
                    thumbnail_url=download_url,
                    extra={
                        "style": style_name,
                        "zoom": z,
                        "latitude": lat,
                        "longitude": lon,
                        "display_name": display_name,
                    },
                )
            )
            if len(out) >= max(1, min(filters.per_page, 5)):
                break
        return out

    def download(self, candidate: Candidate, out_path: Path) -> Path:
        import requests  # lazy

        if not candidate.download_url:
            raise ValueError(f"Candidate {candidate.clip_id} has no download_url")

        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Be a polite tile client: one tile fetch per request at most.
        global _last_tile_at
        wait = 0.15 - (time.monotonic() - _last_tile_at)
        if wait > 0:
            time.sleep(wait)

        last_error: Exception | None = None
        for attempt in range(3):
            try:
                with requests.get(
                    candidate.download_url,
                    stream=True,
                    timeout=60,
                    headers=_DOWNLOAD_HEADERS,
                ) as r:
                    _last_tile_at = time.monotonic()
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
                    time.sleep(0.8 * (2 ** attempt))
        raise last_error if last_error else RuntimeError("download failed")


def _style_name() -> str:
    name = (os.environ.get("OSM_CARTO_STYLE") or "light_all").strip().lower()
    return name if name in _STYLES else "light_all"


def _zoom() -> int:
    try:
        return max(0, min(19, int(os.environ.get("OSM_CARTO_ZOOM") or 13)))
    except (TypeError, ValueError):
        return 13


def _geocode(query: str) -> dict[str, Any] | None:
    import requests  # lazy

    global _last_geocode_at
    wait = 1.1 - (time.monotonic() - _last_geocode_at)
    if wait > 0:
        time.sleep(wait)

    r = requests.get(
        _GEOCODE_URL,
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        timeout=30,
    )
    _last_geocode_at = time.monotonic()
    r.raise_for_status()
    results = r.json() or []
    return results[0] if results else None


def lat_lon_to_tile(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    """Convert WGS84 coordinates to slippy-map XYZ tile indices."""
    z = 2 ** zoom
    x = int((lon + 180.0) / 360.0 * z)
    lat_rad = math.radians(max(-85.05112878, min(85.05112878, lat)))
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * z)
    # Clamp to the valid tile range at this zoom.
    x = max(0, min(z - 1, x))
    y = max(0, min(z - 1, y))
    return x, y


__all__ = ["OSMCartoSource", "lat_lon_to_tile"]
