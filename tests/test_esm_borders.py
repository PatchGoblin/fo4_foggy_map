"""Reading worldspace border regions -- the invisible walls -- out of plugin files."""

import struct
import zlib

import numpy as np
import pytest

from foggymap.fo4_esm import read_borders

COMPRESSED = 0x00040000
BORDER = 0x40


def _sub(sig: bytes, body: bytes) -> bytes:
    return sig + struct.pack("<H", len(body)) + body


def _record(sig: bytes, form_id: int, body: bytes, flags=0, compress=False) -> bytes:
    if compress:
        body = struct.pack("<I", len(body)) + zlib.compress(body)
        flags |= COMPRESSED
    return sig + struct.pack("<IIIIHH", len(body), flags, form_id, 0, 131, 0) + body


def _group(label: bytes, *children: bytes) -> bytes:
    content = b"".join(children)
    return b"GRUP" + struct.pack("<I", 24 + len(content)) + label + struct.pack("<iII", 0, 0, 0) + content


def _region(form_id, worldspace, *polygons, flags=BORDER, compress=False):
    body = _sub(b"EDID", b"Border\x00") + _sub(b"WNAM", struct.pack("<I", worldspace))
    for polygon in polygons:
        body += _sub(b"RPLI", struct.pack("<I", 0))
        body += _sub(b"RPLD", np.asarray(polygon, dtype="<f4").tobytes())
    return _record(b"REGN", form_id, body, flags=flags, compress=compress)


def _plugin(path, masters, *regions):
    header = b"".join(_sub(b"MAST", m.encode() + b"\x00") + _sub(b"DATA", b"\x00" * 8) for m in masters)
    data = (_record(b"TES4", 0, _sub(b"HEDR", b"\x00" * 12) + header)
            + _group(b"WEAP", _record(b"WEAP", 0x99, b""))
            + _group(b"REGN", *regions))
    path.write_bytes(data)
    return str(path)


SQUARE = [(0, 0), (4096, 0), (4096, 4096), (0, 4096)]
TRIANGLE = [(8192, 0), (12288, 0), (8192, 4096)]


def test_a_border_regions_polygons_belong_to_its_worldspace(tmp_path):
    esm = _plugin(tmp_path / "Fallout4.esm", [], _region(0x10, 0x3C, SQUARE, TRIANGLE))

    borders = read_borders(esm)

    assert list(borders) == [("fallout4.esm", 0x3C)]
    assert [p.tolist() for p in borders[("fallout4.esm", 0x3C)]] == [
        [list(map(float, v)) for v in SQUARE], [list(map(float, v)) for v in TRIANGLE]]


def test_regions_that_are_not_borders_are_ignored(tmp_path):
    """Weather, sound and map-name regions share the record type."""
    esm = _plugin(tmp_path / "Fallout4.esm", [], _region(0x10, 0x3C, SQUARE, flags=0))

    assert read_borders(esm) == {}


def test_a_compressed_region_is_read(tmp_path):
    esm = _plugin(tmp_path / "Fallout4.esm", [], _region(0x10, 0x3C, SQUARE, compress=True))

    assert len(read_borders(esm)[("fallout4.esm", 0x3C)]) == 1


def test_a_dlc_border_names_its_worldspace_through_the_master_list(tmp_path):
    """DLCCoast.esm adds a border to the Commonwealth as well as bounding Far Harbor."""
    esm = _plugin(tmp_path / "DLCCoast.esm", ["Fallout4.esm"],
                  _region(0x01000001, 0x0000003C, SQUARE),     # Fallout4.esm's Commonwealth
                  _region(0x01000002, 0x01000B0F, TRIANGLE))   # its own Far Harbor

    borders = read_borders(esm)

    assert set(borders) == {("fallout4.esm", 0x3C), ("dlccoast.esm", 0xB0F)}
