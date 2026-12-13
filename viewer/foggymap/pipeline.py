"""Loading everything for one worldspace and producing the finished fog image."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

import numpy as np
from PIL import Image

from foggymap import config
from foggymap.coverage import (
    SWEPT,
    classify_tiles,
    coverage_mask,
    playable_mask,
    rasterize_path,
    tile_scores,
)
from foggymap.calibration import grid_for
from foggymap.grid import Grid
from foggymap.markers import Poi, disc_mask, load_pois
from foggymap.paths import build_segments, load_samples
from foggymap.render import fog_alpha, tint_map

MANIFEST_NAME = "worldspaces.json"


@dataclass(frozen=True)
class Settings:
    """The knobs worth exposing to the user."""

    sight_distance: float = config.SIGHT_DISTANCE_UNITS
    sight_fraction: float = config.SIGHT_FRACTION
    tile_units: float = config.TILE_UNITS
    poi_fog_radius: float = config.POI_FOG_RADIUS_UNITS
    poi_min_px: int = config.POI_MIN_SCREEN_PX
    close_units: float = config.CELL_UNITS / 4

    # Off is "no spoilers": undiscovered POIs leave no mark, so the map cannot give
    # away a location the player has not found yet.
    show_missed_pois: bool = True

    @property
    def area_radius(self) -> float:
        return config.area_fog_radius_units(self.sight_distance, self.sight_fraction)


@dataclass(frozen=True)
class Worldspace:
    """Static assets for one worldspace, loaded once."""

    editor_id: str
    grid: Grid
    intensity: np.ndarray

    # Whether ``grid`` was measured from the game (see calibration.py) rather than taken
    # from the worldspace's MNAM cells, which put the fog visibly off the player's arrow.
    calibrated: bool = False

    # Pixels inside the worldspace's border regions: everywhere walkable or swimmable,
    # and so the whole of the map for the explored percentage. ``bordered`` is False
    # when the assets carry no borders and the whole image stands in.
    playable: np.ndarray | None = None
    bordered: bool = False


@dataclass(frozen=True)
class FogMap:
    """A rendered fog map plus the numbers worth putting on screen."""

    # None when rendered with ``with_rgb=False``, for callers that need only the mask.
    rgb: np.ndarray | None

    # Raw fog opacity, kept because other renderers (the Pip-Boy exporter) need the
    # mask rather than the tinted image.
    alpha: np.ndarray

    tile_class: np.ndarray
    tile_coverage: np.ndarray

    # Per pixel: ground within sight of the walked path, and ground inside the borders.
    coverage: np.ndarray
    playable: np.ndarray

    # Tiles at least half inside the borders: the ones the tile count is out of.
    playable_tiles: np.ndarray
    pois: list[Poi]
    sample_count: int

    # Where the player was at the most recent sample, if there is one.
    player_position: tuple[float, float] | None

    @property
    def pois_discovered(self) -> int:
        return sum(1 for poi in self.pois if poi.discovered)

    @property
    def percent_area_explored(self) -> float:
        """Share of the walkable and swimmable area within sight of the walked path.

        Measured by area inside the border regions, so exploring all of it is 100%.
        """
        if not self.playable.any():
            return 0.0
        return 100.0 * float(self.coverage[self.playable].mean())

    @property
    def playable_tiles_swept(self) -> int:
        return int(((self.tile_class == SWEPT) & self.playable_tiles).sum())

    @property
    def playable_tile_count(self) -> int:
        return int(self.playable_tiles.sum())


def load_manifest(assets_dir) -> dict:
    with open(os.path.join(str(assets_dir), MANIFEST_NAME), "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_worldspace(assets_dir, editor_id: str) -> Worldspace:
    entry = load_manifest(assets_dir)[editor_id]
    grid, calibrated = grid_for(entry)
    image_path = os.path.join(str(assets_dir), entry["image"])
    intensity = np.array(Image.open(image_path).convert("L"))
    borders = entry.get("border") or []
    return Worldspace(
        editor_id=editor_id,
        grid=grid,
        intensity=intensity,
        calibrated=calibrated,
        playable=playable_mask(grid, borders),
        bordered=bool(borders),
    )


def render(
    worldspace: Worldspace,
    data_dir: str,
    settings: Settings = Settings(),
    with_rgb: bool = True,
) -> FogMap:
    """Build the fog map for one worldspace from the plugin's recorded data.

    ``with_rgb=False`` skips tinting the map art, which only the desktop window shows.
    """
    grid = worldspace.grid
    samples = load_samples(os.path.join(data_dir, f"path_{worldspace.editor_id}.csv"))
    pois = load_pois(os.path.join(data_dir, "markers.csv"), worldspace=worldspace.editor_id)

    coverage = coverage_mask(
        rasterize_path(grid, samples, build_segments(samples)),
        grid,
        radius_units=settings.area_radius,
        close_units=settings.close_units,
    )
    playable = (worldspace.playable if worldspace.playable is not None
                else np.ones(coverage.shape, dtype=bool))
    tile_coverage = tile_scores(coverage, grid, settings.tile_units, within=playable)

    found_points = [(p.x, p.y) for p in pois if p.discovered]
    missed_points = [(p.x, p.y) for p in pois if not p.discovered]
    cleared = disc_mask(grid, found_points, settings.poi_fog_radius, settings.poi_min_px)
    fogged = (
        disc_mask(grid, missed_points, settings.poi_fog_radius, settings.poi_min_px)
        if settings.show_missed_pois
        else np.zeros(coverage.shape, dtype=bool)
    )

    tile_class = classify_tiles(tile_coverage)
    alpha = fog_alpha(
        grid=grid,
        coverage=coverage,
        tile_class=tile_class,
        poi_cleared=cleared,
        poi_fogged=fogged,
        tile_units=settings.tile_units,
        playable=playable,
    )

    # POIs are drawn as scene markers by the viewer, not burnt into the fog: outlines
    # here gave away undiscovered locations and could not be toggled off.
    return FogMap(
        rgb=tint_map(worldspace.intensity, alpha) if with_rgb else None,
        alpha=alpha,
        tile_class=tile_class,
        tile_coverage=tile_coverage,
        coverage=coverage,
        playable=playable,
        playable_tiles=tile_scores(playable, grid, settings.tile_units) >= 0.5,
        pois=pois,
        sample_count=len(samples),
        player_position=(samples[-1].x, samples[-1].y) if samples else None,
    )
