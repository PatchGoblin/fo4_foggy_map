"""Where the game actually draws the world on each Pip-Boy map image."""

import numpy as np
import pytest

from foggymap.calibration import (
    CALIBRATIONS,
    Probe,
    fit_bounds,
    grid_for,
    read_probe,
)
from foggymap.grid import Grid

# The vanilla Commonwealth manifest entry, as build_assets writes it from Fallout4.esm.
VANILLA_COMMONWEALTH = {
    "editor_id": "Commonwealth",
    "nw_cell": [-33, 25],
    "se_cell": [28, -36],
    "width_px": 2048,
    "height_px": 2048,
}

# Measured in game with PipboyProbe=1: the player's world position, and where the
# Pip-Boy drew the PlayerLocMarker in TextureHolder_mc's space. Three corners of the
# map, so a transform that is merely shifted, or scaled about the wrong point, fails.
OBSERVED_ARROWS = [
    ((-122083.43, -97979.20), (156.3, 1606.8)),   # south-west edge
    ((-16715.99, -3112.38), (972.3, 872.1)),      # CIT ruins, mid-map
    ((104362.77, 24881.20), (1910.0, 655.3)),     # far east
]


@pytest.mark.parametrize("world, arrow", OBSERVED_ARROWS)
def test_the_commonwealth_grid_puts_the_player_where_the_pipboy_draws_the_arrow(world, arrow):
    grid, calibrated = grid_for(VANILLA_COMMONWEALTH)

    assert calibrated
    assert grid.to_px(*world) == pytest.approx(arrow, abs=0.3)


def test_the_mnam_cell_bounds_alone_are_measurably_wrong():
    """The reason calibration exists: MNAM put the fog up to 66 px from the arrow."""
    mnam = Grid.from_cells(-33, 25, 28, -36, 2048, 2048)

    errors = [np.hypot(*np.subtract(mnam.to_px(*world), arrow)) for world, arrow in OBSERVED_ARROWS]

    assert min(errors) > 15


def test_a_map_other_than_the_one_measured_is_not_calibrated():
    """A mod that changes the worldspace's map would invalidate the measurement."""
    entry = dict(VANILLA_COMMONWEALTH, nw_cell=[0, 1], se_cell=[1, 0], width_px=64, height_px=64)

    grid, calibrated = grid_for(entry)

    assert not calibrated
    assert grid == Grid.from_cells(0, 1, 1, 0, 64, 64)


def test_an_unmeasured_worldspace_falls_back_to_its_mnam_bounds():
    entry = {"editor_id": "DLC03FarHarbor", "nw_cell": [-16, 17], "se_cell": [19, -18],
             "width_px": 2048, "height_px": 2048}

    grid, calibrated = grid_for(entry)

    assert not calibrated
    assert grid == Grid.from_cells(-16, 17, 19, -18, 2048, 2048)


def test_every_calibration_names_the_map_it_was_measured_on():
    for editor_id, calibration in CALIBRATIONS.items():
        assert calibration.editor_id == editor_id
        assert calibration.width_px > 0 and calibration.height_px > 0


# --- Reading a probe -------------------------------------------------------------------

PROBE_TEXT = """\
opening\t3
worldspace\tCommonwealth
player\t-16715.99\t-3112.38\t886.00
textureholder\tx=0.0 y=30.0 w=2048.0 h=2048.0 scaleX=1.0 scaleY=1.0
# depth\tpath\tclass\tlocal x,y\ttexture x,y\tvisible\ttext
0\tmapPage\t[object Pipboy_MapPage]\t0.0,0.0\t-37.1,1287.5\ttrue\t
2\tmapPage/LocalMapHolder_mc/MarkerHolder_mc\t[object MovieClip]\t0.0,30.0\t-37.1,1306.5\ttrue\t
3\tmapPage/LocalMapHolder_mc/MarkerHolder_mc/instance5\t[object CaveMarker]\t1.0,2.0\t1.0,2.0\ttrue\t
2\tmapPage/WorldMapHolder_mc/MarkerHolder_mc\t[object MovieClip]\t0.0,30.0\t0.0,0.0\ttrue\t
3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance14\t[object GraveyardMarker]\t1011.2,322.8\t1011.2,322.8\ttrue\t
4\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance14/instance156\t[object Shape]\t0.0,0.0\t1011.2,322.8\ttrue\t
3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance15\t[object FarmMarker]\t1380.9,246.4\t1380.8,246.4\ttrue\t
3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance40\t[object QuestMarker]\t645.7,1487.9\t645.7,1487.9\ttrue\t
3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance41\t[object QuestMarkerDoor]\t597.2,1373.7\t597.2,1373.7\ttrue\t
3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/instance156\t[object PlayerLocMarker]\t972.3,872.1\t972.3,872.1\ttrue\t
"""


def test_a_probe_yields_the_player_the_arrow_and_the_location_markers(tmp_path):
    path = tmp_path / "pipboy_probe.txt"
    path.write_text(PROBE_TEXT, encoding="utf-8")

    probe = read_probe(path)

    assert probe.worldspace == "Commonwealth"
    assert probe.player == pytest.approx((-16715.99, -3112.38))
    assert probe.arrow == pytest.approx((972.3, 872.1))
    # Quest markers sit on quest targets rather than map markers, the local map is a
    # different space, and nested shapes are the markers' own artwork.
    assert probe.markers == [pytest.approx((1011.2, 322.8)), pytest.approx((1380.8, 246.4))]


def test_a_probe_taken_indoors_has_no_worldspace(tmp_path):
    path = tmp_path / "pipboy_probe.txt"
    path.write_text(PROBE_TEXT.replace("worldspace\tCommonwealth", "worldspace\t(interior)"),
                    encoding="utf-8")

    assert read_probe(path).worldspace is None


# --- Fitting ---------------------------------------------------------------------------

def synthetic_probe(truth: Grid, rng, shown=60, hidden=40):
    """Markers the map shows, others it does not (undiscovered), and a player."""
    world = rng.uniform([truth.min_x, truth.min_y], [truth.max_x, truth.max_y], (shown + hidden, 2))
    drawn = [truth.to_px(x, y) for x, y in world[:shown]]
    player = (truth.min_x + 0.3 * truth.width_units, truth.min_y + 0.6 * truth.height_units)
    probe = Probe(worldspace="Test", player=player, arrow=truth.to_px(*player), markers=drawn)
    return probe, [tuple(point) for point in world]


def test_fitting_recovers_the_bounds_the_markers_were_drawn_with():
    truth = Grid(min_x=-142268.0, min_y=-154951.0, max_x=122179.0, max_y=109502.0,
                 width_px=2048, height_px=2048)
    probe, world = synthetic_probe(truth, np.random.default_rng(1))

    fit = fit_bounds(probe, world, 2048, 2048)

    assert fit.matched == 60
    assert fit.residual_px < 0.01
    assert (fit.grid.min_x, fit.grid.min_y, fit.grid.max_x, fit.grid.max_y) == pytest.approx(
        (truth.min_x, truth.min_y, truth.max_x, truth.max_y), abs=1.0)


def test_fitting_needs_the_arrow_to_anchor_the_search():
    truth = Grid(0.0, 0.0, 64 * 4096.0, 64 * 4096.0, 2048, 2048)
    probe, world = synthetic_probe(truth, np.random.default_rng(2))

    with pytest.raises(ValueError, match="arrow"):
        fit_bounds(Probe(probe.worldspace, None, None, probe.markers), world, 2048, 2048)


def test_fitting_refuses_a_probe_whose_markers_do_not_agree():
    """Too few matches means the search locked onto noise, not a transform."""
    truth = Grid(0.0, 0.0, 64 * 4096.0, 64 * 4096.0, 2048, 2048)
    rng = np.random.default_rng(3)
    probe, world = synthetic_probe(truth, rng)
    scrambled = Probe(probe.worldspace, probe.player, probe.arrow,
                      [tuple(p) for p in rng.uniform(0, 2048, (60, 2))])

    with pytest.raises(ValueError, match="matched"):
        fit_bounds(scrambled, world, 2048, 2048)
