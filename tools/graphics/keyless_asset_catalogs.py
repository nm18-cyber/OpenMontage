"""Keyless asset catalogs: NASA 3D, OpenMoji, Iconify, and Bunny Fonts.

These are registry-visible `BaseTool`s rather than stock-source adapters:
they download source assets (GLB models, SVG emoji/icons, WOFF2 fonts) into
a project workspace and record provenance. No API key is required for any
of them.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolTier,
)


_USER_AGENT = "OpenMontage/0.1 (keyless asset catalogs)"
_FONT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)


def _get_json(url: str, *, headers: dict[str, str] | None = None, timeout: int = 60) -> Any:
    import requests  # lazy

    r = requests.get(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "application/json", **(headers or {})},
        timeout=timeout,
    )
    r.raise_for_status()
    return r.json()


def _get_text(url: str, *, headers: dict[str, str] | None = None, timeout: int = 60) -> str:
    import requests  # lazy

    r = requests.get(
        url,
        headers={"User-Agent": _USER_AGENT, **(headers or {})},
        timeout=timeout,
    )
    r.raise_for_status()
    return r.text


def _download_file(url: str, destination: Path, *, headers: dict[str, str] | None = None) -> Path:
    import requests  # lazy

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with requests.get(
                url,
                stream=True,
                timeout=180,
                headers={"User-Agent": _USER_AGENT, **(headers or {})},
            ) as r:
                if r.status_code in (429, 503) and attempt < 2:
                    raise requests.HTTPError(f"{r.status_code} throttled")
                r.raise_for_status()
                with open(destination, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 16):
                        if chunk:
                            f.write(chunk)
            return destination
        except Exception as exc:  # noqa: BLE001 - retried then re-raised
            last_error = exc
            if attempt < 2:
                time.sleep(0.5 * (2 ** attempt))
    raise last_error if last_error else RuntimeError(f"download failed: {url}")


def _write_manifest(path: Path, payload: dict[str, Any]) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8"
    )
    return str(path)


def _normalize_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return []


# ----------------------------------------------------------------------
# NASA 3D Resources
# ----------------------------------------------------------------------


_NASA_API = "https://api.github.com/repos/nasa/NASA-3D-Resources/contents"
_NASA_MODELS_PATH = "3D Models"


def _nasa_headers() -> dict[str, str]:
    import os

    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _nasa_model_list(query: str = "") -> list[dict[str, Any]]:
    url = f"{_NASA_API}/{quote(_NASA_MODELS_PATH, safe='')}"
    entries = _get_json(url, headers=_nasa_headers())
    needle = (query or "").strip().lower()
    out: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("type") != "dir":
            continue
        name = str(entry.get("name") or "")
        if needle and needle not in name.lower():
            continue
        out.append(
            {
                "name": name,
                "api_url": entry.get("url"),
                "source_url": entry.get("html_url"),
            }
        )
    return out


def _nasa_model_files(model: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    matches = _nasa_model_list(model)
    if not matches:
        raise ValueError(f"No NASA 3D model matches {model!r}")
    exact = next((m for m in matches if m["name"].lower() == model.lower()), None)
    chosen = exact or matches[0]
    entries = _get_json(str(chosen["api_url"]), headers=_nasa_headers())
    files = [
        {
            "name": entry.get("name"),
            "size": entry.get("size"),
            "download_url": entry.get("download_url"),
        }
        for entry in entries
        if entry.get("type") == "file"
    ]
    return chosen, files


def _pick_glb(files: list[dict[str, Any]]) -> dict[str, Any]:
    glbs = [f for f in files if str(f.get("name") or "").lower().endswith(".glb")]
    if not glbs:
        raise ValueError("NASA 3D model folder contains no .glb file")
    return glbs[0]


class Nasa3DCatalog(BaseTool):
    """Search and download public GLB models from NASA 3D Resources."""

    name = "nasa_3d_catalog"
    version = "0.1.0"
    tier = ToolTier.SOURCE
    capability = "3d_asset_acquisition"
    provider = "nasa"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC
    runtime = ToolRuntime.HYBRID
    dependencies: list[str] = []
    install_instructions = (
        "No API key. Downloads public GLB models from the NASA 3D Resources "
        "GitHub mirror. Optional GITHUB_TOKEN raises the GitHub API rate "
        "limit. Asset usage follows NASA media guidelines; verify the model "
        "page before publication."
    )
    agent_skills = ["threejs-world-generation"]
    best_for = [
        "Spacecraft, rover, satellite, and planetary-surface GLB models",
        "Rights-reviewed 3D assets for Three.js worlds",
    ]
    not_good_for = [
        "Generating a unique mesh from text (use a 3D generation tool)",
        "Guaranteeing a NASA insignia-free commercial license",
    ]
    capabilities = ["nasa_3d_search", "glb_download", "asset_provenance"]
    supports = {"video": False, "image": False, "glb": True}
    input_schema = {
        "type": "object",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "string", "enum": ["list", "inspect", "download"]},
            "query": {"type": "string", "description": "Substring filter for list."},
            "model": {"type": "string", "description": "Exact or partial model name."},
            "output_path": {"type": "string", "description": "Destination .glb file for download."},
        },
    }
    output_schema = {"type": "object"}
    artifact_schema = {"artifact": "3d_world"}
    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=2000, network_required=True
    )
    side_effects = ["downloads a GLB file into the requested workspace"]
    fallback_tools: list[str] = []
    user_visible_verification = [
        "Open the generated *.manifest.json and confirm the model name and license note"
    ]

    def execute(self, params: dict[str, Any]) -> ToolResult:
        operation = params.get("operation")
        try:
            if operation == "list":
                models = _nasa_model_list(str(params.get("query") or ""))
                return ToolResult(
                    success=True,
                    data={"models": models, "count": len(models)},
                )

            model = str(params.get("model") or params.get("query") or "").strip()
            if not model:
                return ToolResult(success=False, error="model is required")

            if operation == "inspect":
                chosen, files = _nasa_model_files(model)
                return ToolResult(
                    success=True,
                    data={"model": chosen, "files": files, "glb": _pick_glb(files)},
                )

            if operation == "download":
                output_path = params.get("output_path")
                if not output_path:
                    return ToolResult(success=False, error="output_path is required")
                chosen, files = _nasa_model_files(model)
                glb = _pick_glb(files)
                destination = Path(str(output_path)).expanduser().resolve()
                if destination.suffix.lower() != ".glb":
                    destination = destination.with_suffix(".glb")
                _download_file(str(glb["download_url"]), destination)
                manifest_path = destination.with_suffix(".manifest.json")
                manifest = _write_manifest(
                    manifest_path,
                    {
                        "source": "NASA 3D Resources",
                        "model": chosen,
                        "file": glb,
                        "license": "NASA media usage guidelines (verify model page)",
                        "downloaded_file": destination.name,
                    },
                )
                return ToolResult(
                    success=True,
                    data={"model": chosen, "file": str(destination), "manifest": manifest},
                    artifacts=[str(destination), manifest],
                )

            return ToolResult(success=False, error=f"Unsupported operation {operation!r}")
        except ValueError as exc:
            return ToolResult(success=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - tool boundary
            return ToolResult(success=False, error=f"{type(exc).__name__}: {exc}")


# ----------------------------------------------------------------------
# OpenMoji
# ----------------------------------------------------------------------


_OPENMOJI_VERSION = "15.1.0"
_OPENMOJI_LICENSE = "CC BY-SA 4.0 (OpenMoji); attribution required"


def _openmoji_base() -> str:
    import os

    version = (os.environ.get("OPENMOJI_VERSION") or _OPENMOJI_VERSION).strip()
    return f"https://cdn.jsdelivr.net/npm/openmoji@{quote(version, safe='')}"


def _openmoji_data() -> list[dict[str, Any]]:
    return list(_get_json(f"{_openmoji_base()}/data/openmoji.json"))


def _openmoji_svg_url(hexcode: str, style: str) -> str:
    return f"{_openmoji_base()}/{quote(style, safe='')}/svg/{quote(hexcode, safe='')}.svg"


class OpenMojiCatalog(BaseTool):
    """Search and download OpenMoji SVG artwork (no API key)."""

    name = "openmoji_catalog"
    version = "0.1.0"
    tier = ToolTier.SOURCE
    capability = "graphic_asset_acquisition"
    provider = "openmoji"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC
    runtime = ToolRuntime.HYBRID
    dependencies: list[str] = []
    install_instructions = (
        "No API key. Uses the OpenMoji npm data file on jsDelivr. OpenMoji "
        "graphics are CC BY-SA 4.0 and require attribution. Optional "
        "OPENMOJI_VERSION pins a different npm version."
    )
    agent_skills: list[str] = []
    best_for = [
        "Emoji-style pictograms with consistent authored artwork",
        "CC BY-SA SVG icons with searchable annotations and tags",
    ]
    not_good_for = [
        "Photorealistic imagery",
        "Assets usable without attribution/share-alike",
    ]
    capabilities = ["openmoji_search", "svg_download", "asset_provenance"]
    supports = {"video": False, "image": True, "svg": True}
    input_schema = {
        "type": "object",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "string", "enum": ["search", "download"]},
            "query": {"type": "string"},
            "hexcode": {"type": "string"},
            "style": {"type": "string", "enum": ["color", "black"], "default": "color"},
            "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
            "output_path": {"type": "string", "description": "Destination .svg file for download."},
        },
    }
    output_schema = {"type": "object"}
    artifact_schema = {"artifact": "image_asset"}
    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=200, network_required=True
    )
    side_effects = ["downloads an SVG into the requested workspace"]
    fallback_tools: list[str] = []
    user_visible_verification = [
        "Open the generated *.manifest.json and keep the OpenMoji attribution in the final video"
    ]

    def execute(self, params: dict[str, Any]) -> ToolResult:
        operation = params.get("operation")
        try:
            if operation == "search":
                query = str(params.get("query") or "").strip().lower()
                limit = max(1, min(int(params.get("limit") or 10), 100))
                matches: list[dict[str, Any]] = []
                for entry in _openmoji_data():
                    haystack = " ".join(
                        str(entry.get(k) or "")
                        for k in ("annotation", "tags", "openmoji_tags", "hexcode", "group")
                    ).lower()
                    if query and query not in haystack:
                        continue
                    matches.append(
                        {
                            "hexcode": entry.get("hexcode"),
                            "annotation": entry.get("annotation"),
                            "group": entry.get("group"),
                            "tags": entry.get("tags"),
                            "svg_url": _openmoji_svg_url(
                                str(entry.get("hexcode") or ""),
                                str(params.get("style") or "color"),
                            ),
                            "source_url": f"https://openmoji.org/library/emoji-{entry.get('hexcode')}",
                        }
                    )
                    if len(matches) >= limit:
                        break
                return ToolResult(
                    success=True,
                    data={"results": matches, "count": len(matches), "license": _OPENMOJI_LICENSE},
                )

            if operation == "download":
                hexcode = str(params.get("hexcode") or "").strip()
                if not hexcode:
                    query = str(params.get("query") or "").strip().lower()
                    found = [
                        entry
                        for entry in _openmoji_data()
                        if query and query in str(entry.get("annotation") or "").lower()
                    ]
                    if not found:
                        return ToolResult(
                            success=False,
                            error="hexcode or a matching query is required",
                        )
                    hexcode = str(found[0].get("hexcode") or "")

                style = str(params.get("style") or "color")
                if style not in ("color", "black"):
                    return ToolResult(success=False, error="style must be color or black")
                output_path = params.get("output_path")
                if not output_path:
                    return ToolResult(success=False, error="output_path is required")

                destination = Path(str(output_path)).expanduser().resolve()
                if destination.suffix.lower() != ".svg":
                    destination = destination.with_suffix(".svg")
                svg_url = _openmoji_svg_url(hexcode, style)
                _download_file(svg_url, destination)
                manifest = _write_manifest(
                    destination.with_suffix(".manifest.json"),
                    {
                        "source": "OpenMoji",
                        "hexcode": hexcode,
                        "style": style,
                        "svg_url": svg_url,
                        "source_url": f"https://openmoji.org/library/emoji-{hexcode}",
                        "license": _OPENMOJI_LICENSE,
                        "attribution": (
                            "All emojis designed by OpenMoji - the open-source emoji "
                            "and icon project. License: CC BY-SA 4.0"
                        ),
                    },
                )
                return ToolResult(
                    success=True,
                    data={"file": str(destination), "manifest": manifest},
                    artifacts=[str(destination), manifest],
                )

            return ToolResult(success=False, error=f"Unsupported operation {operation!r}")
        except Exception as exc:  # noqa: BLE001 - tool boundary
            return ToolResult(success=False, error=f"{type(exc).__name__}: {exc}")


# ----------------------------------------------------------------------
# Iconify (Noto, Tabler, Health Icons, and the wider Iconify catalog)
# ----------------------------------------------------------------------


_ICONIFY_PREFIXES = ("tabler", "noto", "healthicons", "mdi")


class IconifyIcons(BaseTool):
    """Search and download keyless SVG icons from Iconify collections."""

    name = "iconify_icons"
    version = "0.1.0"
    tier = ToolTier.SOURCE
    capability = "graphic_asset_acquisition"
    provider = "iconify"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC
    runtime = ToolRuntime.HYBRID
    dependencies: list[str] = []
    install_instructions = (
        "No API key. Searches Iconify public collections including Tabler "
        "Icons (MIT), Noto Emoji (Apache-2.0), Health Icons (MIT), and "
        "Material Design Icons (Apache-2.0). Downloads SVGs."
    )
    agent_skills: list[str] = []
    best_for = [
        "UI icons, pictograms, and diagram glyphs in a consistent SVG format",
        "Searching Noto, Tabler, and Health Icons through one catalog",
    ]
    not_good_for = [
        "Photorealistic imagery",
        "Raster-only workflows (downloads SVG; convert separately if needed)",
    ]
    capabilities = ["iconify_search", "svg_download", "asset_provenance"]
    supports = {"video": False, "image": True, "svg": True}
    input_schema = {
        "type": "object",
        "required": ["operation"],
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["collections", "search", "download"],
            },
            "query": {"type": "string"},
            "prefix": {
                "type": "string",
                "description": "Iconify collection prefix, e.g. tabler, noto, healthicons.",
            },
            "icon": {"type": "string", "description": "Full icon id, e.g. tabler:rocket."},
            "size": {"type": "integer", "default": 512, "minimum": 16, "maximum": 2048},
            "color": {"type": "string", "description": "Optional CSS colour."},
            "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
            "output_path": {"type": "string", "description": "Destination .svg file for download."},
        },
    }
    output_schema = {"type": "object"}
    artifact_schema = {"artifact": "image_asset"}
    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=200, network_required=True
    )
    side_effects = ["downloads an SVG into the requested workspace"]
    fallback_tools: list[str] = []
    user_visible_verification = [
        "Open the generated *.manifest.json and confirm the collection license"
    ]

    def execute(self, params: dict[str, Any]) -> ToolResult:
        operation = params.get("operation")
        try:
            if operation == "collections":
                collections: dict[str, Any] = {}
                for prefix in _ICONIFY_PREFIXES:
                    try:
                        data = _get_json(
                            f"https://api.iconify.design/collections?prefix={prefix}"
                        )
                    except Exception:  # noqa: BLE001 - one missing set is non-fatal
                        continue
                    for key, value in (data or {}).items():
                        collections[key] = {
                            "name": value.get("name"),
                            "total": value.get("total"),
                            "license": value.get("license"),
                            "author": value.get("author"),
                        }
                return ToolResult(
                    success=True,
                    data={"collections": collections, "count": len(collections)},
                )

            if operation == "search":
                query = str(params.get("query") or "").strip()
                if not query:
                    return ToolResult(success=False, error="query is required")
                limit = max(1, min(int(params.get("limit") or 10), 100))
                api = f"https://api.iconify.design/search?query={quote(query, safe='')}&limit={limit}"
                prefix = str(params.get("prefix") or "").strip()
                if prefix:
                    api += f"&prefix={quote(prefix, safe='')}"
                data = _get_json(api) or {}
                return ToolResult(
                    success=True,
                    data={
                        "icons": data.get("icons") or [],
                        "collections": data.get("collections") or {},
                        "total": data.get("total", len(data.get("icons") or [])),
                    },
                )

            if operation == "download":
                icon = str(params.get("icon") or "").strip()
                if ":" not in icon:
                    return ToolResult(
                        success=False, error="icon must look like 'tabler:rocket'"
                    )
                prefix, name = icon.split(":", 1)
                output_path = params.get("output_path")
                if not output_path:
                    return ToolResult(success=False, error="output_path is required")
                size = max(16, min(int(params.get("size") or 512), 2048))
                url = (
                    f"https://api.iconify.design/{quote(prefix, safe='')}/"
                    f"{quote(name, safe='')}.svg?width={size}&height={size}"
                )
                color = str(params.get("color") or "").strip()
                if color:
                    url += f"&color={quote(color, safe='')}"

                destination = Path(str(output_path)).expanduser().resolve()
                if destination.suffix.lower() != ".svg":
                    destination = destination.with_suffix(".svg")
                _download_file(url, destination)
                manifest = _write_manifest(
                    destination.with_suffix(".manifest.json"),
                    {
                        "source": "Iconify",
                        "icon": icon,
                        "collection_url": f"https://icon-sets.iconify.design/{prefix}/",
                        "svg_url": url,
                        "size": size,
                        "color": color or None,
                        "license": "See collection_url for the collection license",
                    },
                )
                return ToolResult(
                    success=True,
                    data={"file": str(destination), "manifest": manifest},
                    artifacts=[str(destination), manifest],
                )

            return ToolResult(success=False, error=f"Unsupported operation {operation!r}")
        except Exception as exc:  # noqa: BLE001 - tool boundary
            return ToolResult(success=False, error=f"{type(exc).__name__}: {exc}")


# ----------------------------------------------------------------------
# Bunny Fonts
# ----------------------------------------------------------------------


_BUNNY_FAMILIES = (
    "inter",
    "roboto",
    "lato",
    "montserrat",
    "noto-sans",
    "noto-serif",
    "space-grotesk",
)


_FONT_BLOCK_RE = re.compile(r"/\*\s*([^*]+?)\s*\*/\s*@font-face\s*\{(.*?)\}", re.DOTALL)
_FONT_URL_RE = re.compile(r"url\((https?://[^)]+)\)")
_FONT_VALUE_RE = re.compile(r"(font-family|font-style|font-weight):\s*([^;]+);")


def _parse_font_css(css: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for match in _FONT_BLOCK_RE.finditer(css or ""):
        subset = match.group(1).strip()
        body = match.group(2)
        values = {
            key: value.strip().strip("'\"")
            for key, value in _FONT_VALUE_RE.findall(body)
        }
        urls = _FONT_URL_RE.findall(body)
        woff2 = [u for u in urls if u.lower().endswith(".woff2")]
        chosen = woff2[0] if woff2 else (urls[0] if urls else "")
        if not chosen:
            continue
        blocks.append(
            {
                "subset": subset,
                "family": values.get("font-family", ""),
                "style": values.get("font-style", "normal"),
                "weight": values.get("font-weight", "400"),
                "url": chosen,
            }
        )
    return blocks


class BunnyFonts(BaseTool):
    """Fetch webfonts and local CSS from Bunny Fonts (no API key)."""

    name = "bunny_fonts"
    version = "0.1.0"
    tier = ToolTier.SOURCE
    capability = "font_acquisition"
    provider = "bunny"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC
    runtime = ToolRuntime.HYBRID
    dependencies: list[str] = []
    install_instructions = (
        "No API key. Downloads WOFF2 files and a local CSS file from Bunny "
        "Fonts. Most families are SIL Open Font License; confirm the family "
        "license before publishing."
    )
    agent_skills: list[str] = []
    best_for = [
        "Self-hosted webfonts for Remotion or HyperFrames text scenes",
        "Keyless alternatives to the Google Fonts API",
    ]
    not_good_for = [
        "Guaranteeing a specific font license without checking the family page",
        "Variable-font axes beyond the requested static weights",
    ]
    capabilities = ["font_search", "font_download", "asset_provenance"]
    supports = {"video": False, "image": False, "woff2": True}
    input_schema = {
        "type": "object",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "string", "enum": ["list", "download"]},
            "family": {"type": "string", "description": "Bunny Fonts family slug, e.g. inter."},
            "weights": {
                "oneOf": [
                    {"type": "array", "items": {"type": "string"}},
                    {"type": "string", "description": "Comma-separated weights."},
                ]
            },
            "subsets": {
                "oneOf": [
                    {"type": "array", "items": {"type": "string"}},
                    {"type": "string", "description": "Comma-separated subsets."},
                ]
            },
            "output_path": {"type": "string", "description": "Destination directory."},
        },
    }
    output_schema = {"type": "object"}
    artifact_schema = {"artifact": "font_asset"}
    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=200, network_required=True
    )
    side_effects = ["downloads font files and writes local.css into the requested directory"]
    fallback_tools: list[str] = []
    user_visible_verification = [
        "Open local.css and confirm the @font-face src paths point at downloaded files"
    ]

    def execute(self, params: dict[str, Any]) -> ToolResult:
        operation = params.get("operation")
        try:
            if operation == "list":
                return ToolResult(
                    success=True,
                    data={"families": list(_BUNNY_FAMILIES)},
                )

            if operation != "download":
                return ToolResult(success=False, error=f"Unsupported operation {operation!r}")

            family = str(params.get("family") or "").strip()
            if not family:
                return ToolResult(success=False, error="family is required")
            output_path = params.get("output_path")
            if not output_path:
                return ToolResult(success=False, error="output_path is required")

            weights = _normalize_list(params.get("weights")) or ["400"]
            spec = f"{family}:{','.join(weights)}"
            css_url = "https://fonts.bunny.net/css"
            import requests  # lazy

            r = requests.get(
                css_url,
                params={"family": spec},
                headers={"User-Agent": _FONT_USER_AGENT},
                timeout=60,
            )
            r.raise_for_status()
            css = r.text
            blocks = _parse_font_css(css)
            wanted_subsets = {s.lower() for s in _normalize_list(params.get("subsets"))}
            if wanted_subsets:
                blocks = [b for b in blocks if b["subset"].lower() in wanted_subsets]
            if not blocks:
                return ToolResult(
                    success=False,
                    error="No @font-face blocks matched the requested family/weights/subsets",
                )

            root = Path(str(output_path)).expanduser().resolve()
            family_slug = re.sub(r"[^a-z0-9]+", "-", family.lower()).strip("-") or "font"
            font_dir = root / family_slug
            font_dir.mkdir(parents=True, exist_ok=True)

            downloaded: list[str] = []
            local_blocks: list[str] = []
            for block in blocks:
                filename = (
                    f"{block['subset']}-{block['weight']}-{block['style']}.woff2"
                ).replace(" ", "-")
                destination = font_dir / filename
                _download_file(
                    block["url"],
                    destination,
                    headers={"User-Agent": _FONT_USER_AGENT},
                )
                downloaded.append(str(destination))
                local_blocks.append(
                    "/* {subset} */\n"
                    "@font-face {{\n"
                    "  font-family: '{family}';\n"
                    "  font-style: {style};\n"
                    "  font-weight: {weight};\n"
                    "  src: url('{filename}') format('woff2');\n"
                    "}}".format(
                        subset=block["subset"],
                        family=block["family"],
                        style=block["style"],
                        weight=block["weight"],
                        filename=filename,
                    )
                )

            css_path = font_dir / "local.css"
            css_path.write_text("\n\n".join(local_blocks) + "\n", encoding="utf-8")
            manifest = _write_manifest(
                font_dir / "manifest.json",
                {
                    "source": "Bunny Fonts",
                    "family": family,
                    "css_url": f"{css_url}?family={quote(spec, safe='')}",
                    "weights": weights,
                    "subsets": sorted({b["subset"] for b in blocks}),
                    "license": "Check the family page on https://fonts.bunny.net",
                    "files": downloaded,
                },
            )
            return ToolResult(
                success=True,
                data={
                    "css": str(css_path),
                    "manifest": manifest,
                    "faces": len(blocks),
                    "files": downloaded,
                },
                artifacts=[str(css_path), manifest, *downloaded],
            )
        except Exception as exc:  # noqa: BLE001 - tool boundary
            return ToolResult(success=False, error=f"{type(exc).__name__}: {exc}")


__all__ = [
    "Nasa3DCatalog",
    "OpenMojiCatalog",
    "IconifyIcons",
    "BunnyFonts",
    "_parse_font_css",
]
