"""
EifelRP — Offline Grade-Separated, Heading-Aware A* Road Router
=================================================================
Builds a directed road graph from the cached OpenFreeMap vector tiles in
`data/eifel_vectors.json` (`primary`, `secondary`, `local` — excluding dirt
forest tracks, service alleys/parking aisles, and the closed race circuit).

Key routing properties:
  - Elevation-layer separation (`layer` / `brunnel` bridge & tunnel tags):
    crossing overpasses and underpasses stay on distinct graph layers and only
    reconnect at colinear endpoint-to-endpoint bridge abutments / tunnel portals.
  - One-way & surface awareness: softly penalizes driving against `oneway`
    tags (roundabouts, dual carriageways, slip ramps) as well as unpaved and
    private/no-access road segments without stranding fallback routes.
  - Segment projection & heading bias: snaps live GPS coordinates onto nearby
    road segments (not sparse vertices behind the car), penalizes immediate
    U-turns proportional to speed, and uses incoming-edge state tracking near
    the car so A* cannot dodge heading bias by reversing at the very next vertex.
"""

from __future__ import annotations

import heapq
import json
import math
from pathlib import Path
import threading
from typing import Any

from backend.eifel_vectors import BUILTIN_PLACES
from backend.seed_pois import latlon_to_ace_xz

# Realistic paved-road cost multipliers (balanced so long routes prefer B/L
# roads without forcing gratuitous U-turns just to avoid a paved local link).
ROAD_CLASSES: list[tuple[str, float]] = [
    ("primary", 0.78),
    ("secondary", 0.95),
    ("local", 1.28),
]
MIN_ROAD_FACTOR = 0.78
ONEWAY_REVERSE_MULT = 4.8
ONEWAY_SLIP_RAMP_MULT = 1.15
ROUNDABOUT_REVERSE_MULT = 50.0
UNPAVED_MULT = 2.6
PRIVATE_ACCESS_MULT = 4.0

# Tight welding/stitching matches z=14 MVT quantization (~0.6 m/unit at 50.3 N)
# without jumping horizontally across guardrails, slip roads, or ditches.
WELD_CELL_M = 2.5
SAME_LAYER_STITCH_M = 5.5
ABUTMENT_STITCH_M = 5.0
ABUTMENT_MIN_DOT = 0.62  # <= ~51 deg deflection across bridge/tunnel transition
SNAP_MAX_M = 280.0
TURN_AWARE_RADIUS_M = 950.0
HEADING_MIN_SPEED_KMH = 0.0
MAX_ASTAR_EXPANSIONS = 75000


def _unit_vec(dx: float, dz: float) -> tuple[float, float] | None:
    ln = math.hypot(dx, dz)
    if ln <= 1e-4:
        return None
    return dx / ln, dz / ln


class EifelRoadRouter:
    """Lazy-loaded offline A* router operating in ACE world (X, Z) meters."""

    def __init__(self, vectors_path: Path) -> None:
        self.vectors_path = vectors_path
        self._lock = threading.Lock()
        self._loaded_mtime: float | None = None
        self._nodes_x: list[float] = []
        self._nodes_z: list[float] = []
        self._nodes_layer: list[int] = []
        self._adj: list[list[tuple[int, float, float]]] = []  # (nbr, weight, dist_m)
        self._segments: list[tuple[int, int, float, float, int]] = []  # (u, v, fwd_fac, rev_fac, layer)
        self._seg_grid: dict[tuple[int, int], list[int]] = {}
        self._edge_class: dict[tuple[int, int], int] = {}
        self._oneway_fwd: set[tuple[int, int]] = set()
        self._roundabout_nodes: set[int] = set()
        self._node_rb_comp: dict[int, int] = {}
        self._rb_comps: list[dict[str, Any]] = []
        self._places_xz: list[tuple[str, float, float, float]] = []  # (name, x, z, radius_m)
        self._seg_cell = 60.0
        self.bridge_tunnel_edges: int = 0
        self.abutment_links: int = 0

    def _ensure_loaded(self) -> bool:
        if not self.vectors_path.is_file():
            return False
        mtime = self.vectors_path.stat().st_mtime
        if self._loaded_mtime == mtime and self._nodes_x:
            return True

        with self._lock:
            if not self.vectors_path.is_file():
                return False
            mtime = self.vectors_path.stat().st_mtime
            if self._loaded_mtime == mtime and self._nodes_x:
                return True
            self._build_graph()
            self._loaded_mtime = mtime
            return bool(self._nodes_x)

    def _build_graph(self) -> None:
        data = json.loads(self.vectors_path.read_text(encoding="utf-8"))
        roads = data.get("roads") or {}
        road_meta_all = data.get("road_meta") or {}

        weld_map: dict[tuple[int, int, int], int] = {}
        nodes_x: list[float] = []
        nodes_z: list[float] = []
        nodes_layer: list[int] = []
        adj: list[list[tuple[int, float, float]]] = []
        segments: list[tuple[int, int, float, float, int]] = []
        edge_class: dict[tuple[int, int], int] = {}
        oneway_fwd: set[tuple[int, int]] = set()
        # endpoint_id -> list of (neighbor_id, fwd_fac_leaving_ep, rev_fac_entering_ep)
        endpoint_arms: dict[int, list[tuple[int, float, float]]] = {}
        bt_edges = 0

        def get_node(x: float, z: float, layer: int) -> int:
            key = (int(round(x / WELD_CELL_M)), int(round(z / WELD_CELL_M)), layer)
            idx = weld_map.get(key)
            if idx is None:
                idx = len(nodes_x)
                weld_map[key] = idx
                nodes_x.append(x)
                nodes_z.append(z)
                nodes_layer.append(layer)
                adj.append([])
            return idx

        def add_dir_edge(u: int, v: int, dist: float, factor: float) -> None:
            if u == v or dist <= 0.05:
                return
            w = dist * factor
            row = adj[u]
            for i, (nbr, old_w, _old_d) in enumerate(row):
                if nbr == v:
                    if w < old_w:
                        row[i] = (v, w, dist)
                    return
            row.append((v, w, dist))

        def add_road_seg(
            u: int, v: int, dist: float, fwd_fac: float, rev_fac: float, cls_rank: int | None = None
        ) -> None:
            add_dir_edge(u, v, dist, fwd_fac)
            add_dir_edge(v, u, dist, rev_fac)
            if cls_rank is not None:
                if cls_rank < edge_class.get((u, v), 9):
                    edge_class[(u, v)] = cls_rank
                if cls_rank < edge_class.get((v, u), 9):
                    edge_class[(v, u)] = cls_rank
            if rev_fac > fwd_fac * 2.0:
                oneway_fwd.add((u, v))
            elif fwd_fac > rev_fac * 2.0:
                oneway_fwd.add((v, u))

        for cls_rank, (cls_name, base_factor) in enumerate(ROAD_CLASSES):
            lines = roads.get(cls_name) or []
            meta_list = road_meta_all.get(cls_name) or []
            has_meta = len(meta_list) == len(lines)
            for idx_line, flat in enumerate(lines):
                cnt = len(flat) >> 1
                if cnt < 2:
                    continue
                if has_meta:
                    raw_m = meta_list[idx_line]
                    layer = int(raw_m[0]) if len(raw_m) > 0 else 0
                    oneway = int(raw_m[1]) if len(raw_m) > 1 else 0
                    restricted = int(raw_m[2]) if len(raw_m) > 2 else 0
                else:
                    layer, oneway, restricted = 0, 0, 0

                fac = base_factor
                if restricted & 1:
                    fac *= UNPAVED_MULT
                if restricted & 2:
                    fac *= PRIVATE_ACCESS_MULT

                if oneway == 1:
                    fwd_fac = fac
                    rev_fac = fac * ONEWAY_REVERSE_MULT
                elif oneway == -1:
                    fwd_fac = fac * ONEWAY_REVERSE_MULT
                    rev_fac = fac
                else:
                    fwd_fac = fac
                    rev_fac = fac

                nids: list[int] = []
                for j in range(cnt):
                    x, z = latlon_to_ace_xz(flat[j * 2], flat[j * 2 + 1])
                    nid = get_node(x, z, layer)
                    if not nids or nid != nids[-1]:
                        if nids:
                            prev_id = nids[-1]
                            dist = math.hypot(nodes_x[nid] - nodes_x[prev_id], nodes_z[nid] - nodes_z[prev_id])
                            if 0.1 < dist < 600.0:
                                add_road_seg(prev_id, nid, dist, fwd_fac, rev_fac, cls_rank=cls_rank)
                                segments.append((prev_id, nid, fwd_fac, rev_fac, layer))
                                if layer != 0:
                                    bt_edges += 1
                                nids.append(nid)
                        else:
                            nids.append(nid)

                if len(nids) >= 2:
                    endpoint_arms.setdefault(nids[0], []).append((nids[1], fwd_fac, rev_fac))
                    endpoint_arms.setdefault(nids[-1], []).append((nids[-2], rev_fac, fwd_fac))

        # Index segments on a grid for fast stitching and runtime projection snapping
        seg_cell = self._seg_cell
        seg_grid: dict[tuple[int, int], list[int]] = {}
        for s_idx, (u, v, _ff, _rf, _lay) in enumerate(segments):
            x0, z0 = nodes_x[u], nodes_z[u]
            x1, z1 = nodes_x[v], nodes_z[v]
            gx0 = int(math.floor((min(x0, x1) - SAME_LAYER_STITCH_M) / seg_cell))
            gx1 = int(math.floor((max(x0, x1) + SAME_LAYER_STITCH_M) / seg_cell))
            gz0 = int(math.floor((min(z0, z1) - SAME_LAYER_STITCH_M) / seg_cell))
            gz1 = int(math.floor((max(z0, z1) + SAME_LAYER_STITCH_M) / seg_cell))
            for gx in range(gx0, gx1 + 1):
                for gz in range(gz0, gz1 + 1):
                    seg_grid.setdefault((gx, gz), []).append(s_idx)

        # Pass A: Same-layer tile-seam & at-grade T-junction endpoint stitching
        r2_same = SAME_LAYER_STITCH_M * SAME_LAYER_STITCH_M
        for ep in endpoint_arms:
            ex = nodes_x[ep]
            ez = nodes_z[ep]
            elay = nodes_layer[ep]
            cx = int(math.floor(ex / seg_cell))
            cz = int(math.floor(ez / seg_cell))
            existing = {nbr for nbr, _, _ in adj[ep]}
            best_seg: tuple[int, int, float, float, float, float] | None = None
            best_d2 = r2_same
            for s_idx in seg_grid.get((cx, cz), ()):
                u, v, ff, rf, slay = segments[s_idx]
                if slay != elay or u == ep or v == ep or (u in existing and v in existing):
                    continue
                ax, az = nodes_x[u], nodes_z[u]
                abx = nodes_x[v] - ax
                abz = nodes_z[v] - az
                len2 = abx * abx + abz * abz
                t = max(0.0, min(1.0, ((ex - ax) * abx + (ez - az) * abz) / len2)) if len2 > 1e-4 else 0.0
                dx = ax + abx * t - ex
                dz = az + abz * t - ez
                d2 = dx * dx + dz * dz
                if d2 < best_d2:
                    best_d2 = d2
                    best_seg = (u, v, ff, rf, t, math.sqrt(d2))
            if best_seg is not None:
                u, v, ff, rf, t, gap = best_seg
                link_f = max(min(ff, rf), 1.15)
                if t <= 0.05:
                    if u not in existing:
                        add_road_seg(ep, u, gap, link_f, link_f)
                elif t >= 0.95:
                    if v not in existing:
                        add_road_seg(ep, v, gap, link_f, link_f)
                else:
                    # Link endpoint into the interior of the same-layer crossing segment,
                    # preserving its forward (u -> ep -> v) vs reverse (v -> ep -> u) costs.
                    du = math.hypot(nodes_x[u] - ex, nodes_z[u] - ez)
                    dv = math.hypot(nodes_x[v] - ex, nodes_z[v] - ez)
                    add_road_seg(u, ep, du, ff, rf)
                    add_road_seg(ep, v, dv, ff, rf)

        # Pass B: Cross-layer endpoint-to-endpoint stitching ONLY for colinear bridge
        # abutments and tunnel portals (never drops off mid-span onto crossing roads).
        ep_cell = 20.0
        ep_grid: dict[tuple[int, int], list[int]] = {}
        for ep in endpoint_arms:
            ep_grid.setdefault(
                (int(math.floor(nodes_x[ep] / ep_cell)), int(math.floor(nodes_z[ep] / ep_cell))),
                [],
            ).append(ep)

        abutment_links = 0
        for ep, arms_a in endpoint_arms.items():
            elay = nodes_layer[ep]
            if elay == 0:
                continue  # Initiate from each bridge/tunnel endpoint to its approach(es)
            ex, ez = nodes_x[ep], nodes_z[ep]
            cx = int(math.floor(ex / ep_cell))
            cz = int(math.floor(ez / ep_cell))
            candidates: list[int] = []
            for gx in range(cx - 1, cx + 2):
                for gz in range(cz - 1, cz + 2):
                    candidates.extend(ep_grid.get((gx, gz), ()))

            for nbr_a, leave_a, enter_a in arms_a:
                in_a = _unit_vec(ex - nodes_x[nbr_a], ez - nodes_z[nbr_a])
                if in_a is None:
                    continue
                best_hit: tuple[float, int, float, float, float] | None = None
                for other in candidates:
                    if other == ep:
                        continue
                    ldiff = abs(nodes_layer[other] - elay)
                    if ldiff not in (1, 2):
                        continue
                    gap = math.hypot(nodes_x[other] - ex, nodes_z[other] - ez)
                    max_gap = ABUTMENT_STITCH_M if ldiff == 1 else 3.0
                    if gap > max_gap:
                        continue
                    min_dot = ABUTMENT_MIN_DOT if ldiff == 1 else 0.78
                    for nbr_b, leave_b, enter_b in endpoint_arms[other]:
                        out_b = _unit_vec(nodes_x[nbr_b] - nodes_x[other], nodes_z[nbr_b] - nodes_z[other])
                        if out_b is None:
                            continue
                        dot = in_a[0] * out_b[0] + in_a[1] * out_b[1]
                        if dot >= min_dot:
                            score = gap - dot * 2.0
                            if best_hit is None or score < best_hit[0]:
                                f_ab = max(enter_a, leave_b)
                                f_ba = max(enter_b, leave_a)
                                best_hit = (score, other, max(gap, 0.2), f_ab, f_ba)
                if best_hit is not None:
                    _sc, other, gap, f_ab, f_ba = best_hit
                    add_road_seg(ep, other, gap, f_ab, f_ba)
                    abutment_links += 1

        rb_nodes, rb_rings = self._detect_roundabout_nodes(nodes_x, nodes_z, adj, oneway_fwd)
        # Strictly enforce legal European CCW circulation on ALL detected roundabouts
        # (including internal stitched chords and raw segment table used for start/goal snapping).
        cw_pairs: set[tuple[int, int]] = set()
        for ring in rb_rings:
            m = len(ring)
            cx = sum(nodes_x[p] for p in ring) / m
            cz = sum(nodes_z[p] for p in ring) / m
            ring_set = set(ring)
            for u_r in ring_set:
                row = adj[u_r]
                for idx_e, (nbr, old_w, old_d) in enumerate(row):
                    if nbr not in ring_set:
                        continue
                    # In verified ACE axes (+X East, +Z South): cross_c < 0 is legal CCW, > 0 is illegal CW
                    cross_c = (nodes_x[u_r] - cx) * (nodes_z[nbr] - nodes_z[u_r]) - (
                        nodes_z[u_r] - cz
                    ) * (nodes_x[nbr] - nodes_x[u_r])
                    if cross_c < -1e-4:
                        oneway_fwd.add((u_r, nbr))
                        oneway_fwd.discard((nbr, u_r))
                    elif cross_c > 1e-4:
                        cw_pairs.add((u_r, nbr))
                        row[idx_e] = (nbr, max(old_w, old_d) * ROUNDABOUT_REVERSE_MULT, old_d)

        if cw_pairs:
            for s_idx, (su, sv, ff, rf, slay) in enumerate(segments):
                if (su, sv) in cw_pairs:
                    segments[s_idx] = (su, sv, max(ff, 1.0) * ROUNDABOUT_REVERSE_MULT, rf, slay)
                elif (sv, su) in cw_pairs:
                    segments[s_idx] = (su, sv, ff, max(rf, 1.0) * ROUNDABOUT_REVERSE_MULT, slay)

        # Penalize non-roundabout one-way highway slip ramps slightly (1.15x) so A* stays on the
        # main two-way Bundesstraße overpass instead of exiting down a slip ramp & re-entering to
        # shave a few meters off a highway curve, while keeping ramps far faster than local detours.
        for u_ow in range(len(adj)):
            row = adj[u_ow]
            for idx_e, (nbr, old_w, old_d) in enumerate(row):
                if (u_ow, nbr) not in oneway_fwd or (nbr, u_ow) in oneway_fwd:
                    continue
                if u_ow in rb_nodes and nbr in rb_nodes:
                    continue
                if edge_class.get((u_ow, nbr), 9) in (0, 1):
                    row[idx_e] = (nbr, old_w * ONEWAY_SLIP_RAMP_MULT, old_d)

        # Stitch the unmapped Nordschleife Touristenfahrten / Devil's Diner parking lot
        # driveway spine onto the south roundabout entrance stub (3961.2, 4817.8) so cars
        # exiting anywhere in the parking lot enter the roundabout legally CCW instead of
        # snapping across the embankment onto B258 East/West.
        tf_stub: int | None = None
        tf_stub_d = 10.0
        for idx_n in range(len(nodes_x)):
            if idx_n in rb_nodes:
                continue
            d_stub = math.hypot(nodes_x[idx_n] - 3961.2, nodes_z[idx_n] - 4817.8)
            if d_stub < tf_stub_d:
                tf_stub_d = d_stub
                tf_stub = idx_n
        if tf_stub is not None:
            def _add_lot_edge(a_id: int, b_id: int) -> None:
                d_ab = math.hypot(nodes_x[b_id] - nodes_x[a_id], nodes_z[b_id] - nodes_z[a_id])
                if d_ab <= 0.1:
                    return
                fac_lot = 1.35
                add_road_seg(a_id, b_id, d_ab, fac_lot, fac_lot, cls_rank=2)
                s_new = len(segments)
                segments.append((a_id, b_id, fac_lot, fac_lot, 0))
                x0, z0 = nodes_x[a_id], nodes_z[a_id]
                x1, z1 = nodes_x[b_id], nodes_z[b_id]
                gx0 = int(math.floor((min(x0, x1) - SAME_LAYER_STITCH_M) / seg_cell))
                gx1 = int(math.floor((max(x0, x1) + SAME_LAYER_STITCH_M) / seg_cell))
                gz0 = int(math.floor((min(z0, z1) - SAME_LAYER_STITCH_M) / seg_cell))
                gz1 = int(math.floor((max(z0, z1) + SAME_LAYER_STITCH_M) / seg_cell))
                for gx in range(gx0, gx1 + 1):
                    for gz in range(gz0, gz1 + 1):
                        seg_grid.setdefault((gx, gz), []).append(s_new)

            n_throat = get_node(3968.0, 4832.0, 0)
            n_garage = get_node(3962.6, 4844.5, 0)
            n_diner = get_node(3996.7, 4838.9, 0)
            n_east1 = get_node(4032.0, 4838.0, 0)
            n_east2 = get_node(4054.0, 4838.0, 0)
            n_gate = get_node(3979.2, 4874.0, 0)
            for a_id, b_id in (
                (tf_stub, n_throat),
                (n_throat, n_garage),
                (n_throat, n_diner),
                (n_diner, n_east1),
                (n_east1, n_east2),
                (n_diner, n_gate),
            ):
                _add_lot_edge(a_id, b_id)

        # Also stitch the unmapped North exit of the Devil's Diner / Touristenfahrten roundabout
        # (access driveway to Ticketverkauf Touristenfahrten & North overflow lot, present in
        # real life & ACE 0.10 but omitted from OpenFreeMap road vectors) so CCW roundabout exit
        # counts match the real 4-arm roundabout (ENE=1st, Ticketverkauf=2nd, SW Nürburg=3rd).
        tf_north_rb: int | None = None
        tf_north_d = 8.0
        for idx_n in rb_nodes:
            d_nr = math.hypot(nodes_x[idx_n] - 3954.8, nodes_z[idx_n] - 4789.9)
            if d_nr < tf_north_d:
                tf_north_d = d_nr
                tf_north_rb = idx_n
        if tf_north_rb is not None:
            n_ticket_1 = get_node(3956.0, 4771.0, 0)
            n_ticket_2 = get_node(3974.0, 4752.0, 0)
            for a_id, b_id in ((tf_north_rb, n_ticket_1), (n_ticket_1, n_ticket_2)):
                d_ab = math.hypot(nodes_x[b_id] - nodes_x[a_id], nodes_z[b_id] - nodes_z[a_id])
                if d_ab > 0.1:
                    add_road_seg(a_id, b_id, d_ab, 1.65, 1.65, cls_rank=2)

        self._nodes_x = nodes_x
        self._nodes_z = nodes_z
        self._nodes_layer = nodes_layer
        self._adj = adj
        self._segments = segments
        self._seg_grid = seg_grid
        self._edge_class = edge_class
        self._oneway_fwd = oneway_fwd
        self._roundabout_nodes = rb_nodes
        self._node_rb_comp, self._rb_comps = self._build_roundabout_exits(
            nodes_x, nodes_z, adj, oneway_fwd, rb_nodes
        )
        self._places_xz = self._build_places_index(data.get("places") or [])
        self.bridge_tunnel_edges = bt_edges
        self.abutment_links = abutment_links

    @staticmethod
    def _build_roundabout_exits(
        nodes_x: list[float],
        nodes_z: list[float],
        adj: list[list[tuple[int, float, float]]],
        oneway_fwd: set[tuple[int, int]],
        rb_nodes: set[int],
    ) -> tuple[dict[int, int], list[dict[str, Any]]]:
        """Group roundabout ring nodes into components and cluster their physical exits.

        Evaluating exits against the whole roundabout component (in strict CCW angular order)
        prevents off-by-one counts when A* traverses a ring chord that bypasses an interior-
        stitched exit node (e.g. Historisches Fahrerlager B258 / Meuspath), avoids collapsing
        distinct arms on compact roundabouts (<14 m apart), and filters stitched one-way
        entry ramps and micro dead-end stubs.
        """
        seen: set[int] = set()
        node_to_comp: dict[int, int] = {}
        comps: list[dict[str, Any]] = []

        for start in sorted(rb_nodes):
            if start in seen:
                continue
            comp: set[int] = set()
            stack = [start]
            seen.add(start)
            while stack:
                u = stack.pop()
                comp.add(u)
                for v, _w, _d in adj[u]:
                    if v in rb_nodes and v not in seen:
                        seen.add(v)
                        stack.append(v)

            cid = len(comps)
            for u in comp:
                node_to_comp[u] = cid
            cx = sum(nodes_x[u] for u in comp) / len(comp)
            cz = sum(nodes_z[u] for u in comp) / len(comp)

            cands: list[tuple[float, int, int, int, tuple[float, float]]] = []
            for u in sorted(comp):
                for v, _w, d in adj[u]:
                    if v in comp:
                        continue
                    # Skip directly incoming one-way entry ramps
                    if (v, u) in oneway_fwd and (u, v) not in oneway_fwd:
                        continue
                    # Inspect external continuations from `v` to reject micro dead-end stubs (<8 m)
                    # and strictly-incoming one-way entry ramps stitched onto the ring via Pass A.
                    ext_nbrs = [w for w, _xw, _xd in adj[v] if w not in comp]
                    if not ext_nbrs and d < 8.0:
                        continue
                    if ext_nbrs and not any(
                        not ((w, v) in oneway_fwd and (v, w) not in oneway_fwd)
                        for w in ext_nbrs
                    ):
                        continue
                    # Walk up to 2 legal hops away from the ring for a stable continuation tip & heading
                    cur, prev = v, u
                    for _ in range(2):
                        legal_nxts = [
                            w
                            for w, _xw, _xd in adj[cur]
                            if w != prev
                            and w not in comp
                            and not ((w, cur) in oneway_fwd and (cur, w) not in oneway_fwd)
                        ]
                        if len(legal_nxts) != 1:
                            break
                        prev, cur = cur, legal_nxts[0]
                    vec = (
                        _unit_vec(nodes_x[cur] - nodes_x[u], nodes_z[cur] - nodes_z[u])
                        or _unit_vec(nodes_x[v] - nodes_x[u], nodes_z[v] - nodes_z[u])
                        or (1.0, 0.0)
                    )
                    rad_deg = math.degrees(math.atan2(nodes_z[u] - cz, nodes_x[u] - cx))
                    cands.append((rad_deg, u, v, cur, vec))

            clusters: list[dict[str, Any]] = []
            for rad_deg, u, v, tip, vec in cands:
                merged = False
                for cl in clusters:
                    if v in cl["arm_nodes"] or tip in cl["tips"]:
                        cl["items"].append((rad_deg, u, v, tip, vec))
                        cl["ring_nodes"].add(u)
                        cl["arm_nodes"].add(v)
                        cl["tips"].add(tip)
                        merged = True
                        break
                    for c_rad, _cu, _cv, _ctip, c_vec in cl["items"]:
                        ang_diff = abs((rad_deg - c_rad + 180.0) % 360.0 - 180.0)
                        if ang_diff < 25.0 and (vec[0] * c_vec[0] + vec[1] * c_vec[1]) > 0.58:
                            cl["items"].append((rad_deg, u, v, tip, vec))
                            cl["ring_nodes"].add(u)
                            cl["arm_nodes"].add(v)
                            cl["tips"].add(tip)
                            merged = True
                            break
                    if merged:
                        break
                if not merged:
                    clusters.append(
                        {
                            "items": [(rad_deg, u, v, tip, vec)],
                            "ring_nodes": {u},
                            "arm_nodes": {v},
                            "tips": {tip},
                        }
                    )

            exits: list[dict[str, Any]] = []
            for cl in clusters:
                sx_r = sum(math.cos(math.radians(it[0])) for it in cl["items"])
                sz_r = sum(math.sin(math.radians(it[0])) for it in cl["items"])
                mean_rad = math.degrees(math.atan2(sz_r, sx_r))
                vx = sum(it[4][0] for it in cl["items"])
                vz = sum(it[4][1] for it in cl["items"])
                mvec = _unit_vec(vx, vz) or cl["items"][0][4]
                rep_u = cl["items"][0][1]
                exits.append(
                    {
                        "rad_deg": mean_rad,
                        "out_vec": mvec,
                        "ring_nodes": cl["ring_nodes"],
                        "arm_nodes": cl["arm_nodes"],
                        "pos": (nodes_x[rep_u], nodes_z[rep_u]),
                    }
                )
            # Order CCW around center (decreasing atan2 in ACE +X East, +Z South)
            exits.sort(key=lambda e: -e["rad_deg"])
            comps.append({"cx": cx, "cz": cz, "nodes": comp, "exits": exits})

        return node_to_comp, comps

    @staticmethod
    def _build_places_index(raw_places: list[dict[str, Any]]) -> list[tuple[str, float, float, float]]:
        """Build deduplicated (name, x, z, radius_m) list for built-up Eifel villages/towns."""
        radius_by_kind = {"town": 580.0, "village": 400.0}
        seen: set[str] = set()
        out: list[tuple[str, float, float, float]] = []
        for src in (BUILTIN_PLACES, raw_places):
            for p in src:
                name = str(p.get("name") or "").strip()
                if not name:
                    continue
                key = name.lower()
                if key in seen:
                    continue
                kind = str(p.get("kind") or "village").lower()
                if kind not in radius_by_kind:
                    continue
                try:
                    lat = float(p["lat"])
                    lon = float(p["lon"])
                except (KeyError, TypeError, ValueError):
                    continue
                px, pz = latlon_to_ace_xz(lat, lon)
                seen.add(key)
                out.append((name, px, pz, radius_by_kind[kind]))
        return out

    def get_road_speed_limit(self, x: float, z: float) -> dict[str, Any]:
        """Return realistic German StVO road speed limit at ACE world (x, z).

        - Built-up towns/villages/hamlets (Innerorts): 50 km/h
        - Local residential / industrial side streets: 50 km/h
        - Open country roads (Bundesstraße / Landstraße, Außerorts): 100 km/h
        """
        if not self._ensure_loaded():
            return {
                "limit_kmh": 100,
                "unrestricted": False,
                "source": "highway",
                "zone_name": "Eifel Road",
            }

        best_place: tuple[str, float] | None = None
        for pname, px, pz, pradius in self._places_xz:
            d = math.hypot(x - px, z - pz)
            if d <= pradius and (best_place is None or d < best_place[1]):
                best_place = (pname, d)
        if best_place is not None:
            return {
                "limit_kmh": 50,
                "unrestricted": False,
                "source": "village",
                "zone_name": best_place[0],
            }

        cx = int(math.floor(x / self._seg_cell))
        cz = int(math.floor(z / self._seg_cell))
        best_d = 45.0
        best_cls = -1
        nx, nz = self._nodes_x, self._nodes_z
        segs = self._segments
        grid = self._seg_grid
        ecls = self._edge_class
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for idx in grid.get((cx + dx, cz + dz), ()):
                    u, v, _, _, _ = segs[idx]
                    ux, uz, vx, vz = nx[u], nz[u], nx[v], nz[v]
                    abx, abz = vx - ux, vz - uz
                    ab2 = abx * abx + abz * abz
                    t = max(0.0, min(1.0, ((x - ux) * abx + (z - uz) * abz) / ab2)) if ab2 > 1e-6 else 0.0
                    d = math.hypot(x - (ux + t * abx), z - (uz + t * abz))
                    if d < best_d:
                        best_d = d
                        best_cls = ecls.get((u, v), ecls.get((v, u), -1))

        if best_cls == 2 and best_d <= 45.0:
            return {
                "limit_kmh": 50,
                "unrestricted": False,
                "source": "local",
                "zone_name": "Local Road",
            }
        if best_cls == 0:
            return {
                "limit_kmh": 100,
                "unrestricted": False,
                "source": "highway",
                "zone_name": "Bundesstraße",
            }
        if best_cls == 1:
            return {
                "limit_kmh": 100,
                "unrestricted": False,
                "source": "highway",
                "zone_name": "Landstraße",
            }
        return {
            "limit_kmh": 100,
            "unrestricted": False,
            "source": "highway",
            "zone_name": "Eifel Road",
        }

    @staticmethod
    def _detect_roundabout_nodes(
        nx: list[float],
        nz: list[float],
        adj: list[list[tuple[int, float, float]]],
        oneway_fwd: set[tuple[int, int]],
    ) -> tuple[set[int], list[list[int]]]:
        """Find circular roundabout rings in the road graph (works with or without oneway tags).
        Returns (set_of_ring_nodes, list_of_CCW_ordered_rings).
        """
        rb_nodes: set[int] = set()
        rb_rings: list[list[int]] = []
        n_total = len(nx)

        # Roundabouts always have at least 2 spoke junctions (deg >= 3) joined by short curved ring arcs.
        for start in range(n_total):
            if start in rb_nodes or len(adj[start]) < 3:
                continue
            for first_next, _w0, d0 in adj[start]:
                if d0 > 24.0 or first_next in rb_nodes:
                    continue
                if (first_next, start) in oneway_fwd and (start, first_next) not in oneway_fwd:
                    continue
                path = [start, first_next]
                seen = {start, first_next}
                perim = d0
                min_x = min(nx[start], nx[first_next])
                max_x = max(nx[start], nx[first_next])
                min_z = min(nz[start], nz[first_next])
                max_z = max(nz[start], nz[first_next])
                closed = False
                preferred_sign = 0  # +1 CW or -1 CCW locked once the ring bends clearly

                while len(path) <= 36 and perim <= 280.0:
                    cur = path[-1]
                    prev = path[-2]
                    nbrs = adj[cur]
                    if len(nbrs) < 2:
                        break
                    in_v = _unit_vec(nx[cur] - nx[prev], nz[cur] - nz[prev])
                    if in_v is None:
                        break

                    # Close loop back to start once we've traced enough nodes
                    if len(path) >= 5:
                        close_edge = next((d for nb, _w, d in nbrs if nb == start and d <= 24.0), None)
                        if close_edge is not None and perim + close_edge <= 290.0:
                            perim += close_edge
                            closed = True
                            break

                    best_n: int | None = None
                    best_d = 0.0
                    best_score = -999.0
                    best_cross = 0.0
                    for cand, _w, d_step in nbrs:
                        if cand in seen or d_step > 24.0:
                            continue
                        if (cand, cur) in oneway_fwd and (cur, cand) not in oneway_fwd:
                            continue
                        out_v = _unit_vec(nx[cand] - nx[cur], nz[cand] - nz[cur])
                        if out_v is None:
                            continue
                        dot = in_v[0] * out_v[0] + in_v[1] * out_v[1]
                        cross = in_v[0] * out_v[1] - in_v[1] * out_v[0]
                        # Smooth roundabout ring arcs bend <= ~75 deg per vertex
                        if dot < 0.25:
                            continue
                        if preferred_sign != 0 and (cross * preferred_sign) < -0.18:
                            continue
                        # Prefer staying on short curved ring segments (preferring consistent bend)
                        score = dot - d_step * 0.018
                        if preferred_sign != 0 and (cross * preferred_sign) > 0.05:
                            score += 0.25
                        elif len(adj[cand]) == 2:
                            score += 0.12
                        if score > best_score:
                            best_score = score
                            best_n = cand
                            best_d = d_step
                            best_cross = cross

                    if best_n is None:
                        break
                    if preferred_sign == 0 and abs(best_cross) > 0.12:
                        preferred_sign = 1 if best_cross > 0 else -1
                    perim += best_d
                    min_x = min(min_x, nx[best_n])
                    max_x = max(max_x, nx[best_n])
                    min_z = min(min_z, nz[best_n])
                    max_z = max(max_z, nz[best_n])
                    if (max_x - min_x) > 95.0 or (max_z - min_z) > 95.0:
                        break
                    path.append(best_n)
                    seen.add(best_n)

                if not closed or not (34.0 <= perim <= 290.0):
                    continue
                span_x = max_x - min_x
                span_z = max_z - min_z
                if span_x < 10.0 or span_z < 10.0:
                    continue
                if max(span_x, span_z) / min(span_x, span_z) > 1.55:
                    continue

                # Verify genuine circularity around centroid & ~360 deg winding
                m = len(path)
                cx = sum(nx[p] for p in path) / m
                cz = sum(nz[p] for p in path) / m
                radii = [math.hypot(nx[p] - cx, nz[p] - cz) for p in path]
                mean_r = sum(radii) / m
                if not (6.0 <= mean_r <= 46.0):
                    continue
                if min(radii) < mean_r * 0.68 or max(radii) > mean_r * 1.32:
                    continue

                spoke_cnt = sum(1 for p in path if len(adj[p]) >= 3)
                if spoke_cnt < 2:
                    continue

                total_turn = 0.0
                for k in range(m):
                    a = path[(k - 1) % m]
                    b = path[k]
                    c = path[(k + 1) % m]
                    v1 = _unit_vec(nx[b] - nx[a], nz[b] - nz[a])
                    v2 = _unit_vec(nx[c] - nx[b], nz[c] - nz[b])
                    if v1 is not None and v2 is not None:
                        total_turn += math.degrees(
                            math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1])
                        )
                if 300.0 <= abs(total_turn) <= 420.0:
                    # Orient ring strictly CCW (total_turn < 0 in +X East, +Z South = German traffic flow)
                    ccw_ring = list(reversed(path)) if total_turn > 0 else list(path)
                    rb_nodes.update(ccw_ring)
                    rb_rings.append(ccw_ring)
                    break

        return rb_nodes, rb_rings

    def _nearest_segments(
        self, x: float, z: float, *, max_dist: float = SNAP_MAX_M, limit: int = 8
    ) -> list[tuple[float, int, float, float, float]]:
        """Return up to `limit` closest segments as (dist_m, seg_idx, proj_x, proj_z, t)."""
        gs = self._seg_cell
        cx = int(math.floor(x / gs))
        cz = int(math.floor(z / gs))
        max_ring = int(math.ceil(max_dist / gs))
        nx = self._nodes_x
        nz = self._nodes_z
        segs = self._segments
        seen: set[int] = set()
        hits: list[tuple[float, int, float, float, float]] = []
        max_d2 = max_dist * max_dist

        for ring in range(max_ring + 1):
            for gx in range(cx - ring, cx + ring + 1):
                for gz in range(cz - ring, cz + ring + 1):
                    if ring > 0 and abs(gx - cx) < ring and abs(gz - cz) < ring:
                        continue
                    for s_idx in self._seg_grid.get((gx, gz), ()):
                        if s_idx in seen:
                            continue
                        seen.add(s_idx)
                        u, v, _ff, _rf, _lay = segs[s_idx]
                        ax, az = nx[u], nz[u]
                        abx = nx[v] - ax
                        abz = nz[v] - az
                        len2 = abx * abx + abz * abz
                        t = max(0.0, min(1.0, ((x - ax) * abx + (z - az) * abz) / len2)) if len2 > 1e-4 else 0.0
                        px = ax + abx * t
                        pz = az + abz * t
                        d2 = (x - px) ** 2 + (z - pz) ** 2
                        if d2 <= max_d2:
                            hits.append((d2, s_idx, px, pz, t))
            if hits and ring >= 1:
                # Guarantee one extra ring past the first hit so parallel decks/ramps are captured
                best_r = math.sqrt(min(h[0] for h in hits))
                if ring * gs >= best_r + 45.0 and len(hits) >= limit:
                    break

        hits.sort(key=lambda h: h[0])
        return [(math.sqrt(d2), s_idx, px, pz, t) for d2, s_idx, px, pz, t in hits[:limit]]

    def nearest_road_distance(self, x: float, z: float, max_dist: float = 120.0) -> float | None:
        """Return distance in meters to the closest mapped road segment, or None."""
        if not self._ensure_loaded():
            return None
        hits = self._nearest_segments(x, z, max_dist=max_dist, limit=1)
        return round(hits[0][0], 1) if hits else None

    def route(
        self,
        sx: float,
        sz: float,
        tx: float,
        tz: float,
        *,
        heading: float | None = None,
        speed_kmh: float = 0.0,
    ) -> dict[str, Any]:
        direct_dist = math.hypot(tx - sx, tz - sz)
        direct = {
            "mode": "direct",
            "distance_m": int(round(direct_dist)),
            "points": [[round(sx, 1), round(sz, 1)], [round(tx, 1), round(tz, 1)]],
            "maneuvers": [],
            "initial_uturn": False,
        }
        if direct_dist < 30.0 or not self._ensure_loaded():
            return direct

        start_segs = self._nearest_segments(sx, sz, max_dist=SNAP_MAX_M, limit=12)
        goal_segs = self._nearest_segments(tx, tz, max_dist=SNAP_MAX_M, limit=6)
        if not start_segs or not goal_segs:
            return direct

        # Filter start segments to those plausibly representing the driver's road
        # (18 m covers parallel lanes & bridge/underpass crossings without jumping fences onto nearby tracks).
        min_start_d = start_segs[0][0]
        start_cutoff = min(SNAP_MAX_M, min_start_d + (18.0 if min_start_d <= 14.0 else 45.0))
        start_segs = [s for s in start_segs if s[0] <= start_cutoff]

        min_goal_d = goal_segs[0][0]
        goal_cutoff = min(SNAP_MAX_M, min_goal_d + 40.0)
        goal_segs = [s for s in goal_segs if s[0] <= goal_cutoff]

        nx = self._nodes_x
        nz = self._nodes_z
        adj = self._adj
        segs = self._segments
        h_scale = MIN_ROAD_FACTOR

        goal_set: dict[int, tuple[float, float]] = {}  # nid -> (exit_weight, exit_dist_m)
        for snap_d, s_idx, px, pz, _t in goal_segs:
            u, v, ff, rf, _lay = segs[s_idx]
            du = math.hypot(px - nx[u], pz - nz[u])
            dv = math.hypot(px - nx[v], pz - nz[v])
            wu = snap_d * 1.4 + du * ff
            wv = snap_d * 1.4 + dv * rf
            if u not in goal_set or wu < goal_set[u][0]:
                goal_set[u] = (wu, snap_d + du)
            if v not in goal_set or wv < goal_set[v][0]:
                goal_set[v] = (wv, snap_d + dv)

        # ACE 0.10 verified world forward unit vector: (-sin(heading), +cos(heading)).
        # Shared-memory chassis heading is exact even at 0 km/h, so always honor facing
        # direction when provided — routing forward around nearby roundabouts/blocks instead
        # of shooting out the rear bumper.
        has_heading = heading is not None and math.isfinite(heading)
        if has_heading:
            assert heading is not None
            fx = -math.sin(heading)
            fz = math.cos(heading)
            u_turn_pen = min(1150.0, 820.0 + max(0.0, speed_kmh) * 4.5)
        else:
            fx = 0.0
            fz = 1.0
            u_turn_pen = 0.0

        # If moving along a road closely aligned with our heading right underneath us,
        # avoid snapping sideways onto a perpendicular overpass/underpass deck or cross street.
        aligned_on_road = False
        if has_heading:
            for snap_d, s_idx, _px, _pz, _t in start_segs:
                if snap_d > 14.0:
                    break
                u, v, _ff, _rf, _lay = segs[s_idx]
                sv = _unit_vec(nx[v] - nx[u], nz[v] - nz[u])
                if sv is not None and abs(fx * sv[0] + fz * sv[1]) >= 0.72:
                    aligned_on_road = True
                    break

        def heading_penalty(ux: float, uz: float, vx: float, vz: float) -> float:
            if not has_heading:
                return 0.0
            dv = _unit_vec(vx - ux, vz - uz)
            if dv is None:
                return 0.0
            dot = fx * dv[0] + fz * dv[1]
            extra = 1800.0 if (aligned_on_road and abs(dot) < 0.50) else 0.0
            if dot >= 0.55:
                return extra
            return extra + u_turn_pen * (((0.55 - dot) / 1.55) ** 1.35)

        # State is (node_id, prev_node_id) while within TURN_AWARE_RADIUS_M of a
        # moving vehicle so A* cannot dodge heading bias with an immediate 1-hop reversal.
        g_score: dict[tuple[int, int], float] = {}
        d_score: dict[tuple[int, int], float] = {}
        parent: dict[tuple[int, int], tuple[int, int]] = {}
        start_foot: dict[tuple[int, int], tuple[float, float, float]] = {}
        heap: list[tuple[float, int, int]] = []

        def seed_state(
            nid: int, prev_id: int, init_g: float, init_d: float, px: float, pz: float, snap_d: float
        ) -> None:
            st = (nid, prev_id if has_heading else -1)
            if init_g < g_score.get(st, 1e18):
                g_score[st] = init_g
                d_score[st] = init_d
                start_foot[st] = (px, pz, snap_d)
                h = math.hypot(tx - nx[nid], tz - nz[nid]) * h_scale
                heapq.heappush(heap, (init_g + h, st[0], st[1]))

        for snap_d, s_idx, px, pz, _t in start_segs:
            u, v, ff, rf, _lay = segs[s_idx]
            du = math.hypot(nx[u] - px, nz[u] - pz)
            dv = math.hypot(nx[v] - px, nz[v] - pz)
            extra_off = max(0.0, snap_d - (min_start_d + 12.0))
            base_snap = snap_d * 1.8 + extra_off * 10.0
            pen_uv = heading_penalty(nx[u], nz[u], nx[v], nz[v])
            pen_vu = heading_penalty(nx[v], nz[v], nx[u], nz[u])
            seed_state(v, u, base_snap + dv * ff + pen_uv, snap_d + dv, px, pz, snap_d)
            seed_state(u, v, base_snap + du * rf + pen_vu, snap_d + du, px, pz, snap_d)

        best_goal_state: tuple[int, int] | None = None
        best_total_g = 1e18
        # Strongly discourage fake mid-road 180-deg backtracks on non-dead-end vertices
        # so A* routes forward via real turns/roundabouts instead of reversing at the next node.
        backtrack_pen = max(u_turn_pen * 1.4, 1350.0)
        expansions = 0

        while heap and expansions < MAX_ASTAR_EXPANSIONS:
            f_cur, cur, prev = heapq.heappop(heap)
            if f_cur >= best_total_g:
                break
            st = (cur, prev)
            cur_g = g_score.get(st, 1e18)
            h_cur = math.hypot(tx - nx[cur], tz - nz[cur]) * h_scale
            if f_cur > cur_g + h_cur + 1e-3:
                continue

            if cur in goal_set:
                exit_w, _exit_d = goal_set[cur]
                cand_g = cur_g + exit_w
                if cand_g < best_total_g:
                    best_total_g = cand_g
                    best_goal_state = st

            expansions += 1
            cur_d = d_score[st]
            cur_adj = adj[cur]
            deg = len(cur_adj)
            in_vec = _unit_vec(nx[cur] - nx[prev], nz[cur] - nz[prev]) if prev != -1 else None

            for nbr, w, seg_d in cur_adj:
                turn_pen = 0.0
                if prev != -1:
                    if nbr == prev:
                        turn_pen = 80.0 if deg <= 1 else backtrack_pen
                    elif deg >= 3 and in_vec is not None:
                        out_vec = _unit_vec(nx[nbr] - nx[cur], nz[nbr] - nz[cur])
                        if out_vec is not None:
                            dot_t = in_vec[0] * out_vec[0] + in_vec[1] * out_vec[1]
                            if dot_t < -0.92:
                                turn_pen = backtrack_pen
                            elif dot_t < -0.68:
                                turn_pen = 260.0
                nd = cur_d + seg_d
                ng = cur_g + w + turn_pen
                if ng >= best_total_g:
                    continue
                nst = (nbr, cur if (has_heading and nd <= TURN_AWARE_RADIUS_M) else -1)
                if ng < g_score.get(nst, 1e18):
                    g_score[nst] = ng
                    d_score[nst] = nd
                    parent[nst] = st
                    h = math.hypot(tx - nx[nbr], tz - nz[nbr]) * h_scale
                    heapq.heappush(heap, (ng + h, nst[0], nst[1]))

        if best_goal_state is None:
            return direct

        total_m = d_score[best_goal_state] + goal_set[best_goal_state[0]][1]
        # Guard against wildly broken detours across tile artifacts
        if direct_dist > 150.0 and total_m > max(direct_dist * 4.5, direct_dist + 1800.0):
            return direct

        chain: list[list[float]] = []
        chain_nids: list[int] = []
        cursor: tuple[int, int] | None = best_goal_state
        first_state = best_goal_state
        while cursor is not None:
            first_state = cursor
            chain_nids.append(cursor[0])
            chain.append([round(nx[cursor[0]], 1), round(nz[cursor[0]], 1)])
            cursor = parent.get(cursor)
        chain.reverse()
        chain_nids.reverse()

        pts: list[list[float]] = [[round(sx, 1), round(sz, 1)]]
        foot = start_foot.get(first_state)
        if foot is not None and foot[2] >= 18.0:
            pts.append([round(foot[0], 1), round(foot[1], 1)])
        for pt in chain:
            if math.hypot(pt[0] - pts[-1][0], pt[1] - pts[-1][1]) >= 8.0:
                pts.append(pt)
        if math.hypot(tx - pts[-1][0], tz - pts[-1][1]) >= 2.0:
            pts.append([round(tx, 1), round(tz, 1)])

        maneuvers, initial_uturn = self._extract_maneuvers(
            chain_nids,
            sx=sx,
            sz=sz,
            tx=tx,
            tz=tz,
            has_heading=has_heading,
            fx=fx,
            fz=fz,
        )

        return {
            "mode": "road",
            "distance_m": int(round(total_m)),
            "points": pts,
            "maneuvers": maneuvers,
            "initial_uturn": initial_uturn,
        }

    def _extract_maneuvers(
        self,
        nids: list[int],
        *,
        sx: float,
        sz: float,
        tx: float,
        tz: float,
        has_heading: bool,
        fx: float,
        fz: float,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Extract clean turn-by-turn & roundabout maneuvers along `nids`."""
        n_len = len(nids)
        if n_len < 3:
            return [], False

        nx = self._nodes_x
        nz = self._nodes_z
        adj = self._adj
        edge_cls = self._edge_class
        ow_fwd = self._oneway_fwd
        rb_nodes = self._roundabout_nodes

        # Cumulative road distance along chain from car start (sx, sz)
        cum_d: list[float] = [math.hypot(nx[nids[0]] - sx, nz[nids[0]] - sz)]
        for i in range(1, n_len):
            u, v = nids[i - 1], nids[i]
            cum_d.append(cum_d[-1] + math.hypot(nx[v] - nx[u], nz[v] - nz[u]))
        total_road_m = cum_d[-1] + math.hypot(tx - nx[nids[-1]], tz - nz[nids[-1]])

        def _dir_before(idx: int, span_m: float = 24.0) -> tuple[float, float] | None:
            anchor = idx
            acc = 0.0
            while anchor > 0 and acc < span_m:
                acc += math.hypot(nx[nids[anchor]] - nx[nids[anchor - 1]], nz[nids[anchor]] - nz[nids[anchor - 1]])
                anchor -= 1
            return _unit_vec(nx[nids[idx]] - nx[nids[anchor]], nz[nids[idx]] - nz[nids[anchor]])

        def _dir_after(idx: int, span_m: float = 24.0) -> tuple[float, float] | None:
            anchor = idx
            acc = 0.0
            while anchor + 1 < n_len and acc < span_m:
                acc += math.hypot(nx[nids[anchor + 1]] - nx[nids[anchor]], nz[nids[anchor + 1]] - nz[nids[anchor]])
                anchor += 1
            return _unit_vec(nx[nids[anchor]] - nx[nids[idx]], nz[nids[anchor]] - nz[nids[idx]])

        def _signed_deg(v1: tuple[float, float], v2: tuple[float, float]) -> float:
            # Verified ACE world axes (+X East, +Z South): positive angle = RIGHT, negative = LEFT
            return math.degrees(math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1]))

        def _classify_turn(
            ang: float,
            has_fork_alt: bool,
            cls_changed: bool = False,
            is_ramp_exit: bool = False,
        ) -> tuple[str, str, str, str] | None:
            a = abs(ang)
            if is_ramp_exit and a < 34.0:
                if ang >= 0:
                    return ("keep_right", "↗", "Keep right", "keep right")
                return ("keep_left", "↖", "Keep left", "keep left")
            if a < 22.0:
                return None
            if a < 34.0:
                if not (has_fork_alt or cls_changed):
                    return None
                if ang > 0:
                    return ("keep_right", "↗", "Keep right", "keep right")
                return ("keep_left", "↖", "Keep left", "keep left")
            if a < 122.0:
                if ang > 0:
                    return ("turn_right", "↱", "Turn right", "turn right")
                return ("turn_left", "↰", "Turn left", "turn left")
            if a < 152.0:
                if ang > 0:
                    return ("sharp_right", "↱", "Sharp right", "take a sharp right")
                return ("sharp_left", "↰", "Sharp left", "take a sharp left")
            return ("uturn", "↺", "Make a U-turn", "make a U-turn")

        # Initial U-turn check when the car is moving opposite the initial route leg
        initial_uturn = False
        if has_heading and total_road_m >= 45.0:
            init_v = _dir_after(0, span_m=28.0)
            if init_v is not None and (fx * init_v[0] + fz * init_v[1]) < -0.58:
                initial_uturn = True

        ord_short = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", 6: "6th"}
        ord_spoken = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth"}

        raw_events: list[dict[str, Any]] = []
        i = 0
        while i < n_len - 1:
            u = nids[i]

            # 1) Roundabout traversal: collapse the entire ring into one clean instruction
            if u in rb_nodes:
                j = i
                while j + 1 < n_len and nids[j + 1] in rb_nodes:
                    j += 1
                if j > i:
                    u_in = nids[i]
                    u_out = nids[j]
                    prev_arm = nids[i - 1] if i > 0 else -1
                    next_arm = nids[j + 1] if j + 1 < n_len else -1
                    cid = self._node_rb_comp.get(u_in)
                    comp = self._rb_comps[cid] if (cid is not None and cid < len(self._rb_comps)) else None

                    if comp is not None and comp["exits"]:
                        cx_rb = comp["cx"]
                        cz_rb = comp["cz"]
                        exits_rb = comp["exits"]
                        ang_in = math.degrees(math.atan2(nz[u_in] - cz_rb, nx[u_in] - cx_rb))

                        # Identify entry arm cluster if entering on a two-way arm (or starting
                        # directly on the ring right in front of an entrance spoke).
                        entry_idx: int | None = None
                        if prev_arm != -1:
                            for idx_e, ex in enumerate(exits_rb):
                                if prev_arm in ex["arm_nodes"]:
                                    entry_idx = idx_e
                                    break
                        elif i == 0:
                            to_car = _unit_vec(sx - nx[u_in], sz - nz[u_in])
                            if to_car is not None:
                                for idx_e, ex in enumerate(exits_rb):
                                    if u_in in ex["ring_nodes"] and (
                                        to_car[0] * ex["out_vec"][0] + to_car[1] * ex["out_vec"][1]
                                    ) >= 0.35:
                                        entry_idx = idx_e
                                        break

                        if next_arm != -1:
                            exit_idx: int | None = None
                            for idx_e, ex in enumerate(exits_rb):
                                if next_arm in ex["arm_nodes"] and u_out in ex["ring_nodes"]:
                                    exit_idx = idx_e
                                    break
                            if exit_idx is None:
                                for idx_e, ex in enumerate(exits_rb):
                                    if next_arm in ex["arm_nodes"]:
                                        exit_idx = idx_e
                                        break

                            if exit_idx is not None:
                                if entry_idx is not None and exit_idx == entry_idx:
                                    # Full 360-degree U-turn back out the entry arm
                                    raw_exit_num = len(exits_rb)
                                else:
                                    sweep_out = (ang_in - exits_rb[exit_idx]["rad_deg"]) % 360.0
                                    if sweep_out > 350.0 and u_in in exits_rb[exit_idx]["ring_nodes"]:
                                        sweep_out = 0.0
                                    raw_exit_num = 1 + sum(
                                        1
                                        for idx_e, ex in enumerate(exits_rb)
                                        if idx_e != exit_idx
                                        and idx_e != entry_idx
                                        and ((ang_in - ex["rad_deg"]) % 360.0) < sweep_out
                                    )
                            else:
                                ang_out = math.degrees(math.atan2(nz[u_out] - cz_rb, nx[u_out] - cx_rb))
                                sweep_out = (ang_in - ang_out) % 360.0
                                raw_exit_num = 1 + sum(
                                    1
                                    for idx_e, ex in enumerate(exits_rb)
                                    if idx_e != entry_idx
                                    and ((ang_in - ex["rad_deg"]) % 360.0) < sweep_out
                                )
                        else:
                            # Route terminates directly on the roundabout ring (off-road POI/lot)
                            ang_out = math.degrees(math.atan2(nz[u_out] - cz_rb, nx[u_out] - cx_rb))
                            sweep_out = (ang_in - ang_out) % 360.0
                            passed = sorted(
                                (
                                    ((ang_in - ex["rad_deg"]) % 360.0, ex)
                                    for idx_e, ex in enumerate(exits_rb)
                                    if idx_e != entry_idx
                                    and ((ang_in - ex["rad_deg"]) % 360.0) <= sweep_out + 8.0
                                ),
                                key=lambda pair: pair[0],
                            )
                            raw_exit_num = len(passed)
                            if not passed:
                                raw_exit_num = 1
                            else:
                                last_sw, last_ex = passed[-1]
                                lx, lz = last_ex["pos"]
                                dest_v = _unit_vec(tx - lx, tz - lz)
                                same_spoke = (
                                    dest_v is not None
                                    and (
                                        last_ex["out_vec"][0] * dest_v[0]
                                        + last_ex["out_vec"][1] * dest_v[1]
                                    )
                                    >= 0.32
                                )
                                if (
                                    u_out not in last_ex["ring_nodes"]
                                    and (sweep_out - last_sw) >= 22.0
                                    and not same_spoke
                                    and math.hypot(tx - lx, tz - lz) >= 14.0
                                ):
                                    raw_exit_num += 1
                    else:
                        raw_exit_num = 1

                    exit_num = max(1, min(6, raw_exit_num))
                    in_v = _dir_before(i, span_m=26.0) if i > 0 else None
                    out_v = _dir_after(j, span_m=26.0) if j < n_len - 1 else None
                    net_ang = _signed_deg(in_v, out_v) if (in_v is not None and out_v is not None) else 0.0
                    raw_events.append(
                        {
                            "idx_start": i,
                            "idx_end": j,
                            "x": round(nx[u], 1),
                            "z": round(nz[u], 1),
                            "dist_m": cum_d[i],
                            "kind": "roundabout",
                            "angle": net_ang,
                            "exit_num": exit_num,
                            "has_fork_alt": False,
                            "cls_changed": False,
                        }
                    )
                    i = j + 1
                    continue

            if i == 0:
                i += 1
                continue

            # 2) Standard junction / road-class transition / crisp village street corner / backtrack check
            deg = len(adj[u])
            in_cls = edge_cls.get((nids[i - 1], u), 2)
            out_cls = edge_cls.get((u, nids[i + 1]), 2)
            cls_changed = in_cls != out_cls
            is_junction = deg >= 3 or cls_changed
            is_backtrack = nids[i - 1] == nids[i + 1]

            in_med = _dir_before(i, span_m=22.0)
            out_med = _dir_after(i, span_m=22.0)
            in_short = _dir_before(i, span_m=12.0)
            out_short = _dir_after(i, span_m=12.0)
            if in_med is not None and out_med is not None:
                ang_med = _signed_deg(in_med, out_med)
                ang_short = _signed_deg(in_short, out_short) if (in_short is not None and out_short is not None) else ang_med
                # Prefer the sharper angle when short & medium spans turn the same way so nearby curves
                # don't dilute a crisp street turn below threshold.
                if (ang_short * ang_med) > 0 and abs(ang_short) > abs(ang_med):
                    ang = ang_short
                else:
                    ang = ang_med

                is_sharp_local_corner = (
                    not is_junction
                    and in_cls == 2
                    and out_cls == 2
                    and abs(ang_short) >= 64.0
                    and abs(ang_med) >= 50.0
                    and (ang_short * ang_med) > 0
                )

                if is_junction or is_backtrack or is_sharp_local_corner:
                    # Check whether a gentle fork (22..34 deg) has a real competing forward branch,
                    # OR whether the route leaves a two-way highway onto a shallow one-way exit ramp.
                    has_fork_alt = False
                    is_ramp_exit = False
                    ramp_sep_ang = ang
                    in_ow = (nids[i - 1], u) in ow_fwd and (u, nids[i - 1]) not in ow_fwd
                    out_ow = (u, nids[i + 1]) in ow_fwd and (nids[i + 1], u) not in ow_fwd
                    cand_ramp = (
                        deg >= 3
                        and (not in_ow)
                        and out_ow
                        and (u not in rb_nodes)
                        and (nids[i + 1] not in rb_nodes)
                        and out_short is not None
                    )
                    if deg >= 3 and (22.0 <= abs(ang) < 34.0 or cand_ramp):
                        for nbr, _w, _d in adj[u]:
                            if nbr == nids[i - 1] or nbr == nids[i + 1]:
                                continue
                            if (nbr, u) in ow_fwd and (u, nbr) not in ow_fwd:
                                continue
                            alt_v = _unit_vec(nx[nbr] - nx[u], nz[nbr] - nz[u])
                            if alt_v is None:
                                continue
                            fwd_dot = in_med[0] * alt_v[0] + in_med[1] * alt_v[1]
                            if 22.0 <= abs(ang) < 34.0 and fwd_dot >= 0.45:
                                has_fork_alt = True
                            if cand_ramp and fwd_dot >= 0.60 and (u, nbr) not in ow_fwd:
                                sep = _signed_deg(alt_v, out_short)
                                if abs(sep) >= 9.0:
                                    is_ramp_exit = True
                                    has_fork_alt = True
                                    ramp_sep_ang = sep
                    if is_ramp_exit or (
                        abs(ang) >= 22.0 and (abs(ang) >= 34.0 or has_fork_alt or cls_changed or is_sharp_local_corner)
                    ):
                        # Guard against calling a wide smooth bend a U-turn unless truly reversing
                        if abs(ang) >= 152.0 and not is_backtrack and abs(ang_short) < 115.0:
                            ang = math.copysign(130.0, ang)
                        raw_events.append(
                            {
                                "idx_start": i,
                                "idx_end": i,
                                "x": round(nx[u], 1),
                                "z": round(nz[u], 1),
                                "dist_m": cum_d[i],
                                "kind": "turn",
                                "angle": ramp_sep_ang if (is_ramp_exit and abs(ang) < 34.0) else ang,
                                "exit_num": None,
                                "has_fork_alt": has_fork_alt,
                                "cls_changed": cls_changed,
                                "is_ramp_exit": is_ramp_exit,
                            }
                        )
            i += 1

        # Cluster adjacent non-roundabout turn candidates within 34 m so multi-node
        # divided intersections emit one clean turn instead of two partial turns.
        merged: list[dict[str, Any]] = []
        for ev in raw_events:
            if (
                merged
                and ev["kind"] == "turn"
                and merged[-1]["kind"] == "turn"
                and (ev["dist_m"] - merged[-1]["dist_m"]) <= 34.0
                and (ev["angle"] * merged[-1]["angle"]) > 0
            ):
                merged[-1]["idx_end"] = ev["idx_end"]
                merged[-1]["has_fork_alt"] = merged[-1]["has_fork_alt"] or ev["has_fork_alt"]
                merged[-1]["cls_changed"] = merged[-1].get("cls_changed", False) or ev.get("cls_changed", False)
                merged[-1]["is_ramp_exit"] = merged[-1].get("is_ramp_exit", False) or ev.get("is_ramp_exit", False)
                iv = _dir_before(merged[-1]["idx_start"], span_m=24.0)
                ov = _dir_after(merged[-1]["idx_end"], span_m=24.0)
                if iv is not None and ov is not None:
                    merged[-1]["angle"] = _signed_deg(iv, ov)
            else:
                merged.append(ev)

        # Suppress roundabout entry slip-lane flares (within 38 m before entry)
        # and exit merge flares (within 26 m after exit).
        rb_ranges = [
            (float(ev["dist_m"]), cum_d[min(ev["idx_end"], n_len - 1)])
            for ev in merged
            if ev["kind"] == "roundabout"
        ]
        if rb_ranges:
            cleaned: list[dict[str, Any]] = []
            for ev in merged:
                if ev["kind"] == "turn":
                    dm = float(ev["dist_m"])
                    near_rb = any(
                        (rb_start - 38.0) <= dm <= (rb_end + 26.0)
                        for rb_start, rb_end in rb_ranges
                    )
                    if near_rb:
                        continue
                cleaned.append(ev)
            merged = cleaned

        maneuvers: list[dict[str, Any]] = []
        for ev in merged:
            d_from_start = float(ev["dist_m"])
            d_to_goal = total_road_m - d_from_start
            if d_to_goal < 24.0:
                continue  # Arrival prompt handles the final destination
            if d_from_start < 6.0 and ev["kind"] != "roundabout" and abs(ev["angle"]) < 55.0:
                continue

            if ev["kind"] == "roundabout":
                ex_n = int(ev["exit_num"] or 1)
                maneuvers.append(
                    {
                        "x": ev["x"],
                        "z": ev["z"],
                        "dist_from_start_m": int(round(d_from_start)),
                        "type": "roundabout",
                        "glyph": "↻",
                        "label": f"Roundabout · {ord_short.get(ex_n, f'{ex_n}th')} exit",
                        "speech": f"at the roundabout, take the {ord_spoken.get(ex_n, f'{ex_n}th')} exit",
                        "exit_num": ex_n,
                    }
                )
            else:
                cls = _classify_turn(
                    float(ev["angle"]),
                    bool(ev["has_fork_alt"]),
                    bool(ev.get("cls_changed", False)),
                    bool(ev.get("is_ramp_exit", False)),
                )
                if cls is None:
                    continue
                m_type, glyph, label, speech = cls
                maneuvers.append(
                    {
                        "x": ev["x"],
                        "z": ev["z"],
                        "dist_from_start_m": int(round(d_from_start)),
                        "type": m_type,
                        "glyph": glyph,
                        "label": label,
                        "speech": speech,
                        "exit_num": None,
                    }
                )

        return maneuvers, initial_uturn
