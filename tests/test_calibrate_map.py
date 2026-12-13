"""The calibration tool: a probe and markers.csv in, a pasteable Calibration out."""

import ast
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

from calibrate_map import calibration_source  # noqa: E402
from foggymap.calibration import Calibration  # noqa: E402
from foggymap.grid import Grid  # noqa: E402

TRUTH = Grid(min_x=-142268.0, min_y=-154951.0, max_x=122179.0, max_y=109502.0,
             width_px=2048, height_px=2048)


@pytest.fixture
def folders(tmp_path):
    data, assets = tmp_path / "data", tmp_path / "assets"
    data.mkdir()
    assets.mkdir()
    rng = np.random.default_rng(7)
    world = rng.uniform([TRUTH.min_x, TRUTH.min_y], [TRUTH.max_x, TRUTH.max_y], (50, 2))
    player = (-16715.99, -3112.38)

    rows = ["worldspace,form_id,name,x,y,radius,marker_type,discovered,disabled"]
    rows += [f'Commonwealth,0x{i:X},"Place {i}",{x},{y},,3,1,0' for i, (x, y) in enumerate(world)]
    (data / "markers.csv").write_text("\n".join(rows) + "\n")

    probe = ["opening\t1", "worldspace\tCommonwealth", f"player\t{player[0]}\t{player[1]}\t0"]
    for i, (x, y) in enumerate(world):
        col, row = TRUTH.to_px(x, y)
        probe.append(f"3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/i{i}\t[object FarmMarker]"
                     f"\t0,0\t{col:.1f},{row:.1f}\ttrue\t")
    col, row = TRUTH.to_px(*player)
    probe.append(f"3\tmapPage/WorldMapHolder_mc/MarkerHolder_mc/p\t[object PlayerLocMarker]"
                 f"\t0,0\t{col:.1f},{row:.1f}\ttrue\t")
    (data / "pipboy_probe.txt").write_text("\n".join(probe) + "\n")

    (assets / "worldspaces.json").write_text(json.dumps({"Commonwealth": {
        "editor_id": "Commonwealth", "nw_cell": [-33, 25], "se_cell": [28, -36],
        "width_px": 2048, "height_px": 2048, "image": "worldmap_Commonwealth.png",
    }}))
    return data, assets


def test_the_tool_prints_a_calibration_for_the_probed_worldspace(folders):
    data, assets = folders

    source, summary = calibration_source(data, assets)

    # The text is meant to be pasted as source, so check it parses as exactly that call.
    call = ast.parse(source, mode="eval").body
    assert isinstance(call, ast.Call) and call.func.id == "Calibration"
    calibration = Calibration(**{k.arg: ast.literal_eval(k.value) for k in call.keywords})
    assert calibration.editor_id == "Commonwealth"
    assert calibration.nw_cell == (-33, 25) and calibration.se_cell == (28, -36)
    assert (calibration.min_x, calibration.min_y, calibration.max_x, calibration.max_y) == \
        pytest.approx((TRUTH.min_x, TRUTH.min_y, TRUTH.max_x, TRUTH.max_y), abs=20)
    assert "50 of 50" in summary


def test_a_probe_taken_indoors_is_refused(folders):
    data, assets = folders
    probe = data / "pipboy_probe.txt"
    probe.write_text(probe.read_text().replace("worldspace\tCommonwealth", "worldspace\t(interior)"))

    with pytest.raises(SystemExit, match="interior"):
        calibration_source(data, assets)
