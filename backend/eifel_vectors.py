"""
EifelRP — Fast OpenFreeMap (OpenMapTiles) Vector Map Fetcher & Cache
======================================================================
Downloads z=14 Mapbox Vector Tiles (.pbf) covering the Nürburgring / Eifel
Free Roam region from the free, API-keyless OpenFreeMap CDN, decodes them
with a minimal pure-Python Protobuf/MVT v2 decoder (zero pip dependencies),
and saves a compact local JSON file (`data/eifel_vectors.json`) for instant
offline ACE 0.10-styled rendering on the HTML5 canvas radar.

Strictly external & read-only — never touches Assetto Corsa EVO files.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import math
from pathlib import Path
import time
from typing import Any
import urllib.error
import urllib.request

try:
    from backend import APP_VERSION
except ImportError:
    APP_VERSION = "0.3.0"

TILEJSON_URL = "https://tiles.openfreemap.org/planet"
USER_AGENT = f"EifelRP/{APP_VERSION} (+https://github.com/stralec/EifelRP)"

# Wide ~490 km² coverage around Nürburgring & Eifel so even zoomed-out portrait
# views show seamless roads, forests, and villages with no abrupt map cutoff.
EIFEL_BBOX = (50.250, 6.770, 50.445, 7.090)  # (south, west, north, east)
VECTOR_ZOOM = 14
VECTOR_VERSION = 3

_UNPAVED_SURFACES = frozenset(
    {"unpaved", "gravel", "dirt", "grass", "ground", "sand", "mud", "compacted", "fine_gravel"}
)
_ROUTABLE_BUCKETS = frozenset({"primary", "secondary", "local"})


def _extract_road_meta(props: dict[str, Any]) -> list[int]:
    """Return compact [layer, oneway, restricted_bits] from OpenMapTiles properties."""
    brunnel = str(props.get("brunnel") or "").lower()
    raw_layer = props.get("layer")
    try:
        layer = max(-4, min(4, int(raw_layer))) if raw_layer is not None else 0
    except (TypeError, ValueError):
        layer = 0
    if layer == 0:
        if brunnel == "bridge":
            layer = 1
        elif brunnel == "tunnel":
            layer = -1

    raw_ow = props.get("oneway")
    if raw_ow in (1, "1", True, "yes"):
        oneway = 1
    elif raw_ow in (-1, "-1"):
        oneway = -1
    else:
        oneway = 0

    restricted = 0
    if str(props.get("surface") or "").lower() in _UNPAVED_SURFACES:
        restricted |= 1
    if str(props.get("access") or "").lower() in ("no", "private"):
        restricted |= 2
    return [layer, oneway, restricted]

BUILTIN_PLACES: list[dict[str, Any]] = [
    {"name": "Nürburg", "kind": "village", "lat": 50.3419, "lon": 6.9520},
    {"name": "Meuspath", "kind": "village", "lat": 50.3450, "lon": 6.9740},
    {"name": "Quiddelbach", "kind": "village", "lat": 50.3556, "lon": 6.9242},
    {"name": "Drees", "kind": "village", "lat": 50.3403, "lon": 6.9954},
    {"name": "Adenau", "kind": "town", "lat": 50.3822, "lon": 6.9317},
    {"name": "Breidscheid", "kind": "village", "lat": 50.3712, "lon": 6.9518},
    {"name": "Müllenbach", "kind": "village", "lat": 50.3237, "lon": 6.9125},
    {"name": "Barweiler", "kind": "village", "lat": 50.3575, "lon": 6.8653},
    {"name": "Wimbach", "kind": "village", "lat": 50.3698, "lon": 6.9008},
    {"name": "Wiesemscheid", "kind": "village", "lat": 50.3472, "lon": 6.8904},
    {"name": "Bauler", "kind": "village", "lat": 50.3358, "lon": 6.8851},
    {"name": "Döttingen", "kind": "village", "lat": 50.3547, "lon": 7.0085},
    {"name": "Herresbach", "kind": "village", "lat": 50.3652, "lon": 7.0241},
    {"name": "Herschbroich", "kind": "village", "lat": 50.3802, "lon": 6.9614},
    {"name": "Welcherath", "kind": "village", "lat": 50.3198, "lon": 6.9794},
    {"name": "Nitz", "kind": "village", "lat": 50.3456, "lon": 7.0221},
    {"name": "Kottenborn", "kind": "village", "lat": 50.3621, "lon": 6.8950},
    {"name": "Honerath", "kind": "village", "lat": 50.3788, "lon": 6.9094},
    {"name": "Leimbach", "kind": "village", "lat": 50.3974, "lon": 6.9219},
    {"name": "Reifferscheid", "kind": "village", "lat": 50.3944, "lon": 6.8758},
]


# ============================================================================
# Minimal pure-Python Mapbox Vector Tile (MVT v2 / Protobuf wire format) reader
# ============================================================================
def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def _skip_field(buf: bytes, pos: int, wire: int) -> int:
    if wire == 0:
        _, pos = _read_varint(buf, pos)
        return pos
    if wire == 1:
        return pos + 8
    if wire == 2:
        ln, pos = _read_varint(buf, pos)
        return pos + ln
    if wire == 5:
        return pos + 4
    raise ValueError(f"Unsupported protobuf wire type: {wire}")


def _iter_packed_uint32(buf: bytes) -> list[int]:
    out: list[int] = []
    pos = 0
    end = len(buf)
    while pos < end:
        v, pos = _read_varint(buf, pos)
        out.append(v)
    return out


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _decode_mvt_value(buf: bytes) -> Any:
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if field == 1 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            return buf[pos : pos + ln].decode("utf-8", errors="replace")
        elif field in (4, 5) and wire == 0:
            v, pos = _read_varint(buf, pos)
            return v
        elif field == 6 and wire == 0:
            v, pos = _read_varint(buf, pos)
            return _zigzag(v)
        elif field == 7 and wire == 0:
            v, pos = _read_varint(buf, pos)
            return bool(v)
        else:
            pos = _skip_field(buf, pos, wire)
    return None


def _decode_mvt_geometry(geom_type: int, ints: list[int]) -> list[list[tuple[int, int]]]:
    paths: list[list[tuple[int, int]]] = []
    cur: list[tuple[int, int]] = []
    x = 0
    y = 0
    i = 0
    n = len(ints)
    while i < n:
        cmd_int = ints[i]
        i += 1
        cmd = cmd_int & 0x7
        count = cmd_int >> 3
        if cmd == 1:  # MoveTo
            for _ in range(count):
                if cur:
                    paths.append(cur)
                x += _zigzag(ints[i])
                y += _zigzag(ints[i + 1])
                i += 2
                cur = [(x, y)]
        elif cmd == 2:  # LineTo
            for _ in range(count):
                x += _zigzag(ints[i])
                y += _zigzag(ints[i + 1])
                i += 2
                cur.append((x, y))
        elif cmd == 7:  # ClosePath
            if cur:
                paths.append(cur)
                cur = []
    if cur:
        paths.append(cur)
    return paths


def _decode_mvt_tile(buf: bytes, wanted_layers: set[str]) -> dict[str, dict[str, Any]]:
    layers: dict[str, dict[str, Any]] = {}
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if field == 3 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            layer_buf = buf[pos : pos + ln]
            pos += ln
            layer = _decode_mvt_layer(layer_buf, wanted_layers)
            if layer is not None:
                layers[layer["name"]] = layer
        else:
            pos = _skip_field(buf, pos, wire)
    return layers


def _decode_mvt_layer(buf: bytes, wanted_layers: set[str]) -> dict[str, Any] | None:
    name = ""
    extent = 4096
    keys: list[str] = []
    values: list[Any] = []
    raw_features: list[bytes] = []

    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if field == 1 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            name = buf[pos : pos + ln].decode("utf-8", errors="replace")
            pos += ln
        elif field == 2 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            raw_features.append(buf[pos : pos + ln])
            pos += ln
        elif field == 3 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            keys.append(buf[pos : pos + ln].decode("utf-8", errors="replace"))
            pos += ln
        elif field == 4 and wire == 2:
            ln, pos = _read_varint(buf, pos)
            values.append(_decode_mvt_value(buf[pos : pos + ln]))
            pos += ln
        elif field == 5 and wire == 0:
            extent, pos = _read_varint(buf, pos)
        else:
            pos = _skip_field(buf, pos, wire)

    if name not in wanted_layers:
        return None

    features: list[tuple[int, dict[str, Any], list[list[tuple[int, int]]]]] = []
    for fbuf in raw_features:
        fpos = 0
        fend = len(fbuf)
        tag_idxs: list[int] = []
        gtype = 0
        gints: list[int] = []
        while fpos < fend:
            ftag, fpos = _read_varint(fbuf, fpos)
            ff, fw = ftag >> 3, ftag & 7
            if ff == 2 and fw == 2:
                ln, fpos = _read_varint(fbuf, fpos)
                tag_idxs.extend(_iter_packed_uint32(fbuf[fpos : fpos + ln]))
                fpos += ln
            elif ff == 3 and fw == 0:
                gtype, fpos = _read_varint(fbuf, fpos)
            elif ff == 4 and fw == 2:
                ln, fpos = _read_varint(fbuf, fpos)
                gints.extend(_iter_packed_uint32(fbuf[fpos : fpos + ln]))
                fpos += ln
            else:
                fpos = _skip_field(fbuf, fpos, fw)

        props: dict[str, Any] = {}
        for k_i in range(0, len(tag_idxs) - 1, 2):
            ki, vi = tag_idxs[k_i], tag_idxs[k_i + 1]
            if ki < len(keys) and vi < len(values):
                props[keys[ki]] = values[vi]
        paths = _decode_mvt_geometry(gtype, gints)
        features.append((gtype, props, paths))

    return {"name": name, "extent": extent, "features": features}


# ============================================================================
# Slippy tile projection & OpenMapTiles classification
# ============================================================================
def _latlon_to_tile(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 1 << z
    tx = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    ty = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return tx, ty


def _tile_xy_to_latlon(tx: int, ty: int, z: int, px: int, py: int, extent: int) -> tuple[float, float]:
    n = float(1 << z)
    lon = ((tx + px / extent) / n) * 360.0 - 180.0
    lat_r = math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n)))
    return round(math.degrees(lat_r), 5), round(lon, 5)


def _ring_signed_area(pts: list[tuple[int, int]]) -> int:
    area = 0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return area


def _flatten_path(tx: int, ty: int, z: int, extent: int, path: list[tuple[int, int]]) -> list[float]:
    flat: list[float] = []
    for px, py in path:
        lat, lon = _tile_xy_to_latlon(tx, ty, z, px, py, extent)
        flat.append(lat)
        flat.append(lon)
    return flat


def _classify_transport(cls: str, sub: str) -> str | None:
    if cls == "raceway" or sub == "raceway":
        return "raceway"
    if cls in ("motorway", "trunk", "primary"):
        return "primary"
    if cls in ("secondary", "tertiary"):
        return "secondary"
    if cls == "minor":
        return "local"
    if cls == "service":
        return "service"
    if cls == "track":
        return "track"
    return None


def _http_get(url: str, timeout_sec: float) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return data


def fetch_and_cache_eifel_vectors(cache_path: Path, timeout_sec: float = 20.0) -> dict[str, Any]:
    """Fetch z=14 OpenFreeMap vector tiles covering Eifel and pack into compact JSON."""
    tj_bytes = _http_get(TILEJSON_URL, timeout_sec)
    tj = json.loads(tj_bytes.decode("utf-8"))
    templates = tj.get("tiles") or []
    if not templates:
        raise RuntimeError("OpenFreeMap TileJSON returned no tile URL templates.")
    template = str(templates[0])

    south, west, north, east = EIFEL_BBOX
    x_min, y_min = _latlon_to_tile(north, west, VECTOR_ZOOM)
    x_max, y_max = _latlon_to_tile(south, east, VECTOR_ZOOM)
    coords = [(tx, ty) for tx in range(x_min, x_max + 1) for ty in range(y_min, y_max + 1)]
    wanted = {"landcover", "landuse", "water", "building", "transportation", "place"}

    def _fetch_one(coord: tuple[int, int]) -> tuple[int, int, dict[str, dict[str, Any]]]:
        tx, ty = coord
        url = template.replace("{z}", str(VECTOR_ZOOM)).replace("{x}", str(tx)).replace("{y}", str(ty))
        try:
            raw = _http_get(url, timeout_sec)
            return tx, ty, _decode_mvt_tile(raw, wanted)
        except urllib.error.HTTPError as exc:
            if exc.code in (204, 404):
                return tx, ty, {}
            raise

    # Strictly respect OpenFreeMap's max 4 parallel download limit
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_fetch_one, coords))

    lands: dict[str, list[list[float]]] = {
        "field_green": [],
        "field_warm": [],
        "urban": [],
        "water": [],
    }
    roads: dict[str, list[list[float]]] = {
        "track": [],
        "service": [],
        "local": [],
        "secondary": [],
        "primary": [],
        "raceway": [],
    }
    road_meta: dict[str, list[list[int]]] = {
        "local": [],
        "secondary": [],
        "primary": [],
    }
    buildings: list[list[float]] = []
    places: list[dict[str, Any]] = []
    seen_places: set[str] = set()

    for tx, ty, layers in results:
        lc = layers.get("landcover")
        if lc:
            ext = lc["extent"]
            for gtype, props, paths in lc["features"]:
                if gtype != 3:
                    continue
                cls = str(props.get("class") or "")
                bucket = "field_warm" if cls == "farmland" else ("field_green" if cls == "grass" else None)
                if not bucket:
                    continue
                for path in paths:
                    # Keep outer rings only (positive winding area in MVT screen-Y-down space)
                    if len(path) >= 3 and _ring_signed_area(path) > 40:
                        lands[bucket].append(_flatten_path(tx, ty, VECTOR_ZOOM, ext, path))

        lu = layers.get("landuse")
        if lu:
            ext = lu["extent"]
            for gtype, props, paths in lu["features"]:
                if gtype != 3:
                    continue
                cls = str(props.get("class") or "")
                if cls in ("residential", "industrial", "commercial", "retail", "quarry", "railway"):
                    for path in paths:
                        if len(path) >= 3 and _ring_signed_area(path) > 30:
                            lands["urban"].append(_flatten_path(tx, ty, VECTOR_ZOOM, ext, path))

        wt = layers.get("water")
        if wt:
            ext = wt["extent"]
            for gtype, _props, paths in wt["features"]:
                if gtype != 3:
                    continue
                for path in paths:
                    if len(path) >= 3 and _ring_signed_area(path) > 20:
                        lands["water"].append(_flatten_path(tx, ty, VECTOR_ZOOM, ext, path))

        bld = layers.get("building")
        if bld:
            ext = bld["extent"]
            for gtype, _props, paths in bld["features"]:
                if gtype != 3:
                    continue
                for path in paths:
                    if len(path) >= 3 and _ring_signed_area(path) > 12:
                        buildings.append(_flatten_path(tx, ty, VECTOR_ZOOM, ext, path))

        tr = layers.get("transportation")
        if tr:
            ext = tr["extent"]
            for gtype, props, paths in tr["features"]:
                if gtype != 2:
                    continue
                bucket = _classify_transport(
                    str(props.get("class") or ""),
                    str(props.get("subclass") or ""),
                )
                if not bucket:
                    continue
                meta = _extract_road_meta(props) if bucket in _ROUTABLE_BUCKETS else None
                for path in paths:
                    if len(path) >= 2:
                        roads[bucket].append(_flatten_path(tx, ty, VECTOR_ZOOM, ext, path))
                        if meta is not None:
                            road_meta[bucket].append(meta)

        pl = layers.get("place")
        if pl:
            ext = pl["extent"]
            for gtype, props, paths in pl["features"]:
                if gtype != 1 or not paths or not paths[0]:
                    continue
                kind = str(props.get("class") or "")
                if kind not in ("town", "village", "hamlet", "suburb"):
                    continue
                name = str(props.get("name:de") or props.get("name") or "").strip()
                if not name or name in seen_places:
                    continue
                seen_places.add(name)
                px, py = paths[0][0]
                lat, lon = _tile_xy_to_latlon(tx, ty, VECTOR_ZOOM, px, py, ext)
                places.append({"name": name, "kind": kind, "lat": lat, "lon": lon})

    for bp in BUILTIN_PLACES:
        if bp["name"] not in seen_places:
            places.append(bp)

    packed = {
        "version": VECTOR_VERSION,
        "source": "OpenFreeMap (OpenMapTiles)",
        "tile_count": len(coords),
        "bbox": list(EIFEL_BBOX),
        "generated_at": int(time.time()),
        "attribution": "© OpenStreetMap © OpenFreeMap",
        "counts": {
            "roads": sum(len(v) for v in roads.values()),
            "raceway": len(roads["raceway"]),
            "lands": sum(len(v) for v in lands.values()),
            "buildings": len(buildings),
            "places": len(places),
            "bridges_tunnels": sum(
                1 for lst in road_meta.values() for m in lst if m[0] != 0
            ),
            "oneways": sum(
                1 for lst in road_meta.values() for m in lst if m[1] != 0
            ),
        },
        "lands": lands,
        "buildings": buildings,
        "roads": roads,
        "road_meta": road_meta,
        "places": places,
    }

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(packed, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache_path)
    return packed
