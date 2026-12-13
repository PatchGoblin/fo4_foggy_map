"""Where the game actually draws the world on each Pip-Boy map image.

A worldspace's WRLD MNAM record names the cells its map covers, and it was long
assumed the map image spans exactly those cells. It does not. Probing the Pip-Boy
(PipboyProbe=1 in FoggyMap.ini) showed the Commonwealth image spans about 64.6 cells
at 129.1 units per pixel, not 62 at 124: fog built from MNAM landed up to 66 px from
the player's arrow, worst at the map's edges.

So each map's true bounds are measured from the game and recorded here. A calibration
applies only to the exact map it was measured on -- same MNAM cells, same image size --
because a mod that redraws the map would invalidate it. Anything else falls back to
MNAM and says so.

To calibrate a worldspace: set PipboyProbe=1, open the Pip-Boy map there for two
seconds, then run ``tools/calibrate_map.py`` and paste what it prints below.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from foggymap.grid import Grid


@dataclass(frozen=True)
class Calibration:
    """A map image's measured world bounds, and the map they were measured on."""

    editor_id: str
    nw_cell: tuple[int, int]
    se_cell: tuple[int, int]
    width_px: int
    height_px: int
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def matches(self, entry: dict) -> bool:
        return (
            entry.get("editor_id") == self.editor_id
            and tuple(entry.get("nw_cell", ())) == self.nw_cell
            and tuple(entry.get("se_cell", ())) == self.se_cell
            and entry.get("width_px") == self.width_px
            and entry.get("height_px") == self.height_px
        )

    def grid(self) -> Grid:
        return Grid(self.min_x, self.min_y, self.max_x, self.max_y, self.width_px, self.height_px)


CALIBRATIONS: dict[str, Calibration] = {
    # Measured 2026-12-13 from 131 of 132 world-map markers, residual under 0.1 px, and
    # checked against the player arrow at the south-west edge, mid-map and far east.
    "Commonwealth": Calibration(
        editor_id="Commonwealth",
        nw_cell=(-33, 25),
        se_cell=(28, -36),
        width_px=2048,
        height_px=2048,
        min_x=-142266.5,
        min_y=-154947.6,
        max_x=122184.3,
        max_y=109496.2,
    ),
}


def grid_for(entry: dict) -> tuple[Grid, bool]:
    """The grid for a manifest entry, and whether it is a measured calibration."""
    calibration = CALIBRATIONS.get(entry.get("editor_id", ""))
    if calibration is not None and calibration.matches(entry):
        return calibration.grid(), True
    grid = Grid.from_cells(
        nw_cell_x=entry["nw_cell"][0],
        nw_cell_y=entry["nw_cell"][1],
        se_cell_x=entry["se_cell"][0],
        se_cell_y=entry["se_cell"][1],
        width_px=entry["width_px"],
        height_px=entry["height_px"],
    )
    return grid, False


# --- Measuring a calibration from a Pip-Boy probe ---------------------------------------

@dataclass(frozen=True)
class Probe:
    """What pipboy_probe.txt says the game drew on the world map, in map-image pixels."""

    worldspace: str | None
    player: tuple[float, float] | None
    arrow: tuple[float, float] | None
    markers: list[tuple[float, float]]


_WORLD_MARKERS = "/WorldMapHolder_mc/MarkerHolder_mc/"


def read_probe(path) -> Probe:
    """Parse a probe file written by the plugin.

    Only direct children of the world map's marker holder count. Quest markers sit on
    quest targets rather than map markers, so they are left out; the PlayerLocMarker
    is the player's arrow.
    """
    worldspace = None
    player = None
    arrow = None
    markers: list[tuple[float, float]] = []

    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            fields = line.rstrip("\n").split("\t")
            if fields[0] == "worldspace" and len(fields) > 1:
                worldspace = None if fields[1].startswith("(") else fields[1]
            elif fields[0] == "player" and len(fields) > 2:
                player = (float(fields[1]), float(fields[2]))
            elif fields[0] == "3" and len(fields) > 4 and _WORLD_MARKERS in fields[1]:
                try:
                    col, row = (float(value) for value in fields[4].split(","))
                except ValueError:
                    continue
                if "PlayerLocMarker" in fields[2]:
                    arrow = (col, row)
                elif "Quest" not in fields[2]:
                    markers.append((col, row))

    return Probe(worldspace=worldspace, player=player, arrow=arrow, markers=markers)


@dataclass(frozen=True)
class Fit:
    grid: Grid
    matched: int
    residual_px: float


def fit_bounds(
    probe: Probe,
    world_markers: list[tuple[float, float]],
    width_px: int,
    height_px: int,
    match_px: float = 1.5,
) -> Fit:
    """Find the world bounds that put ``world_markers`` where the game drew them.

    The player's arrow pins one exact correspondence, which leaves only the scale to
    search: every marker the map shows must then land on a drawn marker. Markers the
    map does not show (undiscovered ones) simply find no partner. The winner is refined
    by least squares per axis over everything it matched.
    """
    if probe.arrow is None or probe.player is None:
        raise ValueError("the probe has no player arrow to anchor the fit")
    if not probe.markers:
        raise ValueError("the probe has no world-map markers")

    drawn = np.asarray(probe.markers, dtype=float)
    world = np.asarray(world_markers, dtype=float)
    tree = cKDTree(drawn)
    (anchor_col, anchor_row), (anchor_x, anchor_y) = probe.arrow, probe.player

    def project(units_per_px: float) -> np.ndarray:
        return np.column_stack((
            anchor_col + (world[:, 0] - anchor_x) / units_per_px,
            anchor_row - (world[:, 1] - anchor_y) / units_per_px,
        ))

    def matched_count(points: np.ndarray) -> int:
        distance, index = tree.query(points)
        return len(set(index[distance < match_px]))

    # Fine enough that a marker 2000 px from the arrow moves under half a pixel per step.
    candidates = np.arange(40.0, 400.0, 0.02)
    best = max(candidates, key=lambda units: matched_count(project(units)))

    # Least squares per axis: col = ax * x + cx, row = ay * y + cy.
    points = project(best)
    for _ in range(3):
        distance, index = tree.query(points)
        pairs = distance < match_px
        if pairs.sum() < 2:
            break
        xs, ys = world[pairs, 0], world[pairs, 1]
        ax, cx = np.polyfit(xs, drawn[index[pairs], 0], 1)
        ay, cy = np.polyfit(ys, drawn[index[pairs], 1], 1)
        points = np.column_stack((ax * world[:, 0] + cx, ay * world[:, 1] + cy))

    distance, index = tree.query(points)
    pairs = distance < match_px
    matched = len(set(index[pairs]))
    needed = max(8, len(drawn) // 2)
    if matched < needed:
        raise ValueError(
            f"only {matched} of {len(drawn)} drawn markers matched a known marker "
            f"(need {needed}); the probe and markers.csv do not describe the same map"
        )

    grid = Grid(
        min_x=-cx / ax,
        max_x=(width_px - cx) / ax,
        max_y=-cy / ay,
        min_y=(height_px - cy) / ay,
        width_px=width_px,
        height_px=height_px,
    )
    return Fit(grid=grid, matched=matched, residual_px=float(np.median(distance[pairs])))
