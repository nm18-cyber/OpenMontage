"""Offline tests for the keyless media/font/3D additions."""

from tools.tool_registry import registry
from tools.video.stock_sources import all_sources
from tools.video.stock_sources.gbif import normalize_license
from tools.video.stock_sources.inaturalist import upgrade_photo_url
from tools.video.stock_sources.openclipart import parse_search_page
from tools.video.stock_sources.osm_carto import lat_lon_to_tile
from tools.graphics.keyless_asset_catalogs import _parse_font_css


def test_keyless_sources_are_autodiscovered():
    names = {source.name for source in all_sources()}
    assert {
        "inaturalist",
        "gbif",
        "openclipart",
        "osm_carto",
    }.issubset(names)


def test_keyless_tools_are_registered_and_available():
    registry.clear()
    registry.discover()
    for name in (
        "nasa_3d_catalog",
        "openmoji_catalog",
        "iconify_icons",
        "bunny_fonts",
    ):
        tool = registry.get(name)
        assert tool is not None
        assert tool.get_status().value == "available"


def test_inaturalist_photo_url_upgrade():
    assert (
        upgrade_photo_url(
            "https://inaturalist-open-data.s3.amazonaws.com/photos/1/square.jpg"
        )
        == "https://inaturalist-open-data.s3.amazonaws.com/photos/1/original.jpg"
    )


def test_gbif_license_normalization():
    assert normalize_license("http://creativecommons.org/publicdomain/zero/1.0/legalcode") == "CC0 1.0"
    assert normalize_license("CC_BY_4_0") == "CC BY 4.0"
    assert normalize_license("CC_BY_SA_4_0") == "CC BY-SA 4.0"


def test_openclipart_search_page_parser():
    html = """
    <div class="artwork">
      <a href="/detail/311714/rocket">
        <picture data-ocal-clip-id="311714">
          <source type="image/webp" srcset="/image/200px/311714.webp" />
          <img src="/image/200px/311714" width="200" height="200" alt="Rocket" />
        </picture>
      </a>
    </div>
    """
    candidates = parse_search_page(html, 10)
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.source == "openclipart"
    assert cand.source_id == "311714"
    assert cand.download_url == "https://openclipart.org/image/800px/311714"
    assert cand.extra["svg_url"] == "https://openclipart.org/download/311714/rocket.svg"


def test_osm_tile_coordinates():
    assert lat_lon_to_tile(0.0, 0.0, 0) == (0, 0)
    assert lat_lon_to_tile(0.0, 0.0, 1) == (1, 1)


def test_bunny_font_css_parser_extracts_woff2():
    css = """
    /* latin */
    @font-face {
      font-family: 'Inter';
      font-style: normal;
      font-weight: 400;
      src: url(https://fonts.bunny.net/inter/files/inter-latin-400-normal.woff2) format('woff2'), url(https://fonts.bunny.net/inter/files/inter-latin-400-normal.woff) format('woff');
      unicode-range: U+0000-00FF;
    }
    """
    blocks = _parse_font_css(css)
    assert len(blocks) == 1
    assert blocks[0]["subset"] == "latin"
    assert blocks[0]["family"] == "Inter"
    assert blocks[0]["url"].endswith(".woff2")
