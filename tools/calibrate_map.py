"""Measure where the game draws a worldspace on its Pip-Boy map, from a probe.

Set PipboyProbe=1 in FoggyMap.ini, open the Pip-Boy world map in the worldspace to
calibrate and wait two seconds, then run this. Paste what it prints into CALIBRATIONS
in viewer/foggymap/calibration.py.

    python tools/calibrate_map.py [--data %LOCALAPPDATA%\\FoggyMap] [--assets <dir>]
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "viewer"))

from foggymap.calibration import fit_bounds, read_probe  # noqa: E402
from foggymap.markers import load_pois  # noqa: E402
from foggymap.pipeline import load_manifest  # noqa: E402


def calibration_source(data_dir, assets_dir) -> tuple[str, str]:
    """The Calibration(...) text to paste, and a one-line account of the fit."""
    probe = read_probe(os.path.join(str(data_dir), "pipboy_probe.txt"))
    if probe.worldspace is None:
        raise SystemExit("the probe was taken in an interior; open the map outdoors")

    entry = load_manifest(assets_dir)[probe.worldspace]
    pois = load_pois(os.path.join(str(data_dir), "markers.csv"), worldspace=probe.worldspace)
    try:
        fit = fit_bounds(probe, [(p.x, p.y) for p in pois], entry["width_px"], entry["height_px"])
    except ValueError as error:
        raise SystemExit(f"cannot calibrate {probe.worldspace}: {error}") from error

    grid = fit.grid
    source = (
        f"Calibration(\n"
        f"    editor_id={probe.worldspace!r},\n"
        f"    nw_cell={tuple(entry['nw_cell'])!r},\n"
        f"    se_cell={tuple(entry['se_cell'])!r},\n"
        f"    width_px={entry['width_px']},\n"
        f"    height_px={entry['height_px']},\n"
        f"    min_x={grid.min_x:.1f},\n"
        f"    min_y={grid.min_y:.1f},\n"
        f"    max_x={grid.max_x:.1f},\n"
        f"    max_y={grid.max_y:.1f},\n"
        f")"
    )
    summary = (
        f"{probe.worldspace}: {fit.matched} of {len(probe.markers)} drawn markers matched, "
        f"median residual {fit.residual_px:.3f} px, "
        f"{grid.units_per_px_x:.3f} x {grid.units_per_px_y:.3f} units/px"
    )
    return source, summary


def main() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=os.path.join(os.environ.get("LOCALAPPDATA", ""), "FoggyMap"),
                        help="the plugin's output folder, holding pipboy_probe.txt and markers.csv")
    parser.add_argument("--assets", default=os.path.join(root, "assets"),
                        help="the folder holding worldspaces.json")
    args = parser.parse_args()

    source, summary = calibration_source(args.data, args.assets)
    print(summary)
    print(source)


if __name__ == "__main__":
    main()
