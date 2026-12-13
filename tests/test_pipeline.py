"""End-to-end rendering of one worldspace from recorded data files."""

import json

import numpy as np
import pytest
from PIL import Image

from foggymap.pipeline import Settings, load_worldspace, render

CELL = 4096
MARKER_HEADER = "worldspace,form_id,name,x,y,radius,marker_type,discovered"


def make_assets(directory, cells=4, px=128, border=None):
    """A square worldspace whose west half is drawn land and east half is blank water.

    ``border`` is the manifest's list of border polygons; None leaves the key out.
    """
    intensity = np.zeros((px, px), dtype=np.uint8)
    intensity[:, : px // 2 : 4] = 180
    Image.fromarray(intensity, mode="L").save(directory / "worldmap_Test.png")
    (directory / "worldspaces.json").write_text(
        json.dumps({
            "Test": {
                "editor_id": "Test",
                "nw_cell": [0, cells - 1],
                "se_cell": [cells - 1, 0],
                "width_px": px,
                "height_px": px,
                "image": "worldmap_Test.png",
                **({} if border is None else {"border": border}),
            }
        })
    )
    return directory


@pytest.fixture
def assets(tmp_path):
    """A tiny 4x4 cell worldspace, smaller than one sight radius across."""
    return make_assets(tmp_path)


@pytest.fixture
def wide_assets(tmp_path):
    """A 16x16 cell worldspace, big enough for coverage not to saturate."""
    return make_assets(tmp_path, cells=16, px=512)


@pytest.fixture
def data(tmp_path):
    directory = tmp_path / "data"
    directory.mkdir()
    return directory


def write_path(data, samples):
    rows = "\n".join(f"{t},{x},{y},0.0" for t, x, y in samples)
    (data / "path_Test.csv").write_text(f"t_ms,x,y,z\n{rows}\n")


def test_an_empty_data_directory_renders_a_fully_fogged_map(assets, data):
    worldspace = load_worldspace(assets, "Test")

    fog = render(worldspace, str(data))

    assert fog.rgb.shape == (128, 128, 3)
    assert fog.sample_count == 0
    assert fog.percent_area_explored == 0.0
    assert fog.playable_tiles_swept == 0


def test_walking_raises_the_explored_percentage(assets, data):
    worldspace = load_worldspace(assets, "Test")
    before = render(worldspace, str(data)).percent_area_explored

    write_path(data, [(i * 1000, 0.5 * CELL, 0.2 * CELL + i * 200.0) for i in range(60)])
    after = render(worldspace, str(data)).percent_area_explored

    assert after > before
    assert 0.0 < after < 100.0


WEST_HALF = [[[0, 0], [2 * CELL, 0], [2 * CELL, 4 * CELL], [0, 4 * CELL]]]


def test_the_percentage_is_of_the_area_inside_the_borders(tmp_path, data):
    """Walking or swimming, anywhere the invisible walls allow is the whole of the map."""
    worldspace = load_worldspace(make_assets(tmp_path, border=WEST_HALF), "Test")
    write_path(data, [(i * 1000, 0.5 * CELL, 0.1 * CELL + i * 200.0) for i in range(80)])

    fog = render(worldspace, str(data))

    playable = worldspace.playable
    expected = 100.0 * fog.coverage[playable].mean()
    assert fog.percent_area_explored == pytest.approx(expected)
    assert fog.percent_area_explored > 100.0 * fog.coverage.mean(), "the east half is no denominator"


def test_ground_outside_the_borders_never_counts(tmp_path, data):
    worldspace = load_worldspace(make_assets(tmp_path, border=WEST_HALF), "Test")
    write_path(data, [(i * 1000, 3.9 * CELL, 0.1 * CELL + i * 200.0) for i in range(80)])
    far_east_only = render(worldspace, str(data))

    assert far_east_only.percent_area_explored < 100.0 * far_east_only.coverage.mean()


def test_covering_all_of_the_playable_area_reaches_one_hundred_percent(tmp_path, data):
    small = [[[1.5 * CELL, 1.5 * CELL], [2.5 * CELL, 1.5 * CELL], [2.5 * CELL, 2.5 * CELL],
              [1.5 * CELL, 2.5 * CELL]]]
    worldspace = load_worldspace(make_assets(tmp_path, border=small), "Test")
    write_path(data, [(0, 2 * CELL, 2 * CELL)])

    assert render(worldspace, str(data)).percent_area_explored == 100.0


def test_without_borders_the_whole_map_is_the_denominator(assets, data):
    worldspace = load_worldspace(assets, "Test")
    write_path(data, [(i * 1000, 0.5 * CELL, 0.1 * CELL + i * 200.0) for i in range(80)])

    fog = render(worldspace, str(data))

    assert not worldspace.bordered
    assert fog.percent_area_explored == pytest.approx(100.0 * fog.coverage.mean())


def test_tiles_are_counted_where_the_map_is_playable(tmp_path, data):
    worldspace = load_worldspace(make_assets(tmp_path, border=WEST_HALF), "Test")

    fog = render(worldspace, str(data))

    assert worldspace.bordered
    assert fog.playable_tile_count == 8, "4x4 tiles, west half inside the border"


def test_an_undiscovered_poi_darkens_swept_ground_in_the_final_image(assets, data):
    """Proves the POI layer actually reaches the pixels, not just the counts."""
    write_path(data, [(i * 1000, 0.5 * CELL + i * 150.0, 1.5 * CELL) for i in range(60)])
    (data / "markers.csv").write_text(
        f"{MARKER_HEADER}\nTest,0x2,Missed,{1.5 * CELL},{1.5 * CELL},,1,0\n"
    )
    worldspace = load_worldspace(assets, "Test")

    with_poi = render(worldspace, str(data))
    without_poi = render(worldspace, str(data), Settings(poi_fog_radius=0.0, poi_min_px=0))

    col, row = worldspace.grid.to_px(1.5 * CELL, 1.5 * CELL)
    at_poi = with_poi.rgb[int(row), int(col)].astype(int).sum()
    same_spot_without = without_poi.rgb[int(row), int(col)].astype(int).sum()
    assert at_poi < same_spot_without, "the missed POI should re-fog its own disc"


def test_no_poi_is_outlined_in_the_rendered_fog(assets, data):
    """Outlines on undiscovered POIs gave away locations the player had not found yet.
    POIs are drawn as scene markers by the viewer instead, so the fog carries no rings."""
    (data / "markers.csv").write_text(
        f"{MARKER_HEADER}\n"
        f"Test,0x1,Found,{1.0 * CELL},{3.0 * CELL},,1,1\n"
        f"Test,0x2,Missed,{1.0 * CELL},{1.0 * CELL},,1,0\n"
    )
    worldspace = load_worldspace(assets, "Test")

    rgb = render(worldspace, str(data)).rgb
    colours = {tuple(int(v) for v in c) for c in rgb.reshape(-1, 3)}

    assert not any(max(c) > 200 and c[2] < 120 for c in colours), (
        f"found a warm highlight colour in the fog: {colours}"
    )


def test_hiding_missed_pois_stops_them_darkening_the_map(assets, data):
    """No-spoilers mode: an undiscovered POI must leave no trace of where it is."""
    write_path(data, [(i * 1000, 0.5 * CELL + i * 150.0, 1.5 * CELL) for i in range(60)])
    (data / "markers.csv").write_text(
        f"{MARKER_HEADER}\nTest,0x2,Missed,{1.5 * CELL},{1.5 * CELL},,1,0\n"
    )
    worldspace = load_worldspace(assets, "Test")
    col, row = worldspace.grid.to_px(1.5 * CELL, 1.5 * CELL)

    shown = render(worldspace, str(data), Settings(show_missed_pois=True))
    hidden = render(worldspace, str(data), Settings(show_missed_pois=False))

    at_shown = shown.rgb[int(row), int(col)].astype(int).sum()
    at_hidden = hidden.rgb[int(row), int(col)].astype(int).sum()
    assert at_hidden > at_shown, "hiding the POI should leave the swept ground clear"


def test_the_fog_alpha_mask_is_exposed_for_other_renderers(assets, data):
    """The Pip-Boy exporter needs the raw opacity, not the tinted RGB."""
    worldspace = load_worldspace(assets, "Test")

    fog = render(worldspace, str(data))

    assert fog.alpha.shape == worldspace.intensity.shape
    assert fog.alpha.max() > 0.0, "an unexplored map should be fogged"
    assert fog.alpha.max() <= 1.0


def test_the_latest_sample_is_the_player_position(assets, data):
    write_path(data, [(0, 1000.0, 2000.0), (1000, 1100.0, 2100.0)])
    worldspace = load_worldspace(assets, "Test")

    fog = render(worldspace, str(data))

    assert fog.player_position == (1100.0, 2100.0)


def test_player_position_is_unknown_without_samples(assets, data):
    worldspace = load_worldspace(assets, "Test")

    assert render(worldspace, str(data)).player_position is None


def test_smoothing_is_applied_so_parallel_passes_read_as_one_blob(wide_assets, data):
    """Two passes just too far apart must not leave a permanent pinstripe."""
    radius = Settings().area_radius
    gap = 400.0
    south = 3 * CELL
    north = south + 2 * radius + gap
    samples = [(i * 1000, 2 * CELL + i * 150.0, south) for i in range(60)]
    samples += [(60_000 + i * 1000, 2 * CELL + i * 150.0, north) for i in range(60)]
    write_path(data, samples)
    worldspace = load_worldspace(wide_assets, "Test")

    smoothed = render(worldspace, str(data), Settings(close_units=gap))
    unsmoothed = render(worldspace, str(data), Settings(close_units=0.0))

    assert smoothed.percent_area_explored > unsmoothed.percent_area_explored


def test_poi_counts_come_from_the_marker_file(assets, data):
    (data / "markers.csv").write_text(
        f"{MARKER_HEADER}\n"
        "Test,0x1,Found,2048,2048,,1,1\n"
        "Test,0x2,Missed,6144,6144,,1,0\n"
        "Other,0x3,Elsewhere,0,0,,1,1\n"
    )
    worldspace = load_worldspace(assets, "Test")

    fog = render(worldspace, str(data))

    assert len(fog.pois) == 2, "the other worldspace's marker is excluded"
    assert fog.pois_discovered == 1


def test_rendering_without_rgb_skips_the_tint_but_keeps_the_fog(wide_assets, data):
    """The Pip-Boy exporter only needs the mask; tinting the map cost it a third of a
    second per update for an image nobody looked at."""
    worldspace = load_worldspace(wide_assets, "Test")
    write_path(data, [(i * 1000, 2 * CELL, 2 * CELL + i * 300.0) for i in range(30)])

    full = render(worldspace, str(data))
    mask_only = render(worldspace, str(data), with_rgb=False)

    assert mask_only.rgb is None
    np.testing.assert_array_equal(mask_only.alpha, full.alpha)


def test_a_vanilla_commonwealth_uses_the_measured_pipboy_bounds(tmp_path):
    """MNAM alone put the fog up to 66 px from the player's arrow; see calibration.py."""
    Image.fromarray(np.zeros((2048, 2048), dtype=np.uint8), mode="L").save(tmp_path / "w.png")
    (tmp_path / "worldspaces.json").write_text(json.dumps({"Commonwealth": {
        "editor_id": "Commonwealth", "nw_cell": [-33, 25], "se_cell": [28, -36],
        "width_px": 2048, "height_px": 2048, "image": "w.png",
    }}))

    worldspace = load_worldspace(tmp_path, "Commonwealth")

    assert worldspace.calibrated
    # Where the Pip-Boy drew the player's arrow at the CIT ruins.
    assert worldspace.grid.to_px(-16715.99, -3112.38) == pytest.approx((972.3, 872.1), abs=0.3)


def test_an_unmeasured_map_is_loaded_from_its_mnam_bounds_and_flagged(assets):
    worldspace = load_worldspace(assets, "Test")

    assert not worldspace.calibrated
    assert worldspace.grid.units_per_px_x == 4 * CELL / 128


def test_the_fog_stops_at_the_border(tmp_path, data):
    worldspace = load_worldspace(make_assets(tmp_path, border=WEST_HALF), "Test")

    fog = render(worldspace, str(data))

    assert fog.alpha[:, :48].min() > 0, "unexplored inside the border"
    assert fog.alpha[:, 80:].max() == 0, "nothing beyond it"


def test_a_tile_straddling_the_border_is_swept_once_its_playable_part_is(tmp_path, data):
    """Otherwise coastal tiles could never clear, however thoroughly walked."""
    straddling = [[[0, 0], [1.5 * CELL, 0], [1.5 * CELL, 4 * CELL], [0, 4 * CELL]]]
    worldspace = load_worldspace(make_assets(tmp_path, cells=4, px=128, border=straddling), "Test")
    # Seeing a cell either side of x = 0.75 cells covers the whole playable strip, but
    # only x 1 to 1.75 of tile column 1: three quarters of the tile, short of swept.
    write_path(data, [(i * 1000, 0.75 * CELL, i * 200.0) for i in range(82)])

    fog = render(worldspace, str(data), Settings(sight_distance=CELL, sight_fraction=1.0))

    from foggymap.coverage import SWEPT
    assert fog.tile_class[1, 1] == SWEPT, "tile (1,1) is half beyond the border"
