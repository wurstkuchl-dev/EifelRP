"""
EifelRP — Pure-Python ISO/IEC 18004 QR Code SVG Generator (Zero Dependencies)
=============================================================================
Standards-compliant QR Code encoder (Byte mode, Error Correction Level M,
Versions 1–6 up to 106 UTF-8 bytes) written purely in Python stdlib.

Used to render a crisp, instant-scan QR code inside EifelOS Settings -> Real
Phone (Wi-Fi QR) so players can point their iPhone/Android camera at the screen
and open `http://<LAN-IP>:<port>/phone.html` with zero typing.
"""

from __future__ import annotations

# ISO/IEC 18004 Table 9 — Error Correction Level M (Versions 1..6):
# version -> (total_data_cw, ec_cw_per_block, num_blocks, alignment_centers)
_VERSION_SPECS: dict[int, tuple[int, int, int, tuple[int, ...]]] = {
    1: (16, 10, 1, ()),
    2: (28, 16, 1, (6, 18)),
    3: (44, 26, 1, (6, 22)),
    4: (64, 18, 2, (6, 26)),
    5: (86, 24, 2, (6, 30)),
    6: (108, 16, 4, (6, 34)),
}

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data) :]


def _select_version(payload_len: int) -> int:
    # Byte mode overhead: 4-bit mode + 8-bit char count (versions 1..9) + up to 4-bit terminator
    for ver, (data_cw, _, _, _) in _VERSION_SPECS.items():
        if payload_len + 2 <= data_cw:
            return ver
    raise ValueError(f"QR payload too long ({payload_len} bytes; max 106 bytes).")


def _encode_codewords(payload: bytes, version: int) -> list[int]:
    total_data_cw, ec_cw_per_block, num_blocks, _ = _VERSION_SPECS[version]
    bits: list[int] = []

    def append_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode indicator (0100) + 8-bit length + UTF-8 bytes
    append_bits(0b0100, 4)
    append_bits(len(payload), 8)
    for b in payload:
        append_bits(b, 8)

    cap_bits = total_data_cw * 8
    # Terminator (up to 4 zero bits)
    append_bits(0, min(4, cap_bits - len(bits)))
    # Pad to byte boundary
    if len(bits) % 8:
        append_bits(0, 8 - (len(bits) % 8))

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for b in bits[i : i + 8]:
            byte_val = (byte_val << 1) | b
        data_cw.append(byte_val)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[pad_idx & 1])
        pad_idx += 1

    # Split into equal-sized blocks (all V1..V6 Level M blocks divide evenly)
    block_len = total_data_cw // num_blocks
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    for b in range(num_blocks):
        blk = data_cw[b * block_len : (b + 1) * block_len]
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_cw_per_block))

    # Interleave data codewords, then ECC codewords
    interleaved: list[int] = []
    for i in range(block_len):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ec_cw_per_block):
        for blk in ec_blocks:
            interleaved.append(blk[i])
    return interleaved


def _place_function_patterns(size: int, align_centers: tuple[int, ...]) -> tuple[list[list[bool]], list[list[bool]]]:
    grid = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = dark
            is_func[r][c] = True

    def draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_core))

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2) == 0
        set_fn(6, i, dark)
        set_fn(i, 6, dark)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if (ar <= 8 and ac <= 8) or (ar <= 8 and ac >= size - 9) or (ar >= size - 9 and ac <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_fn(ar + dr, ac + dc, dark)

    # Reserve format info strips + fixed dark module
    for i in range(9):
        if i != 6:
            set_fn(8, i, False)
            set_fn(i, 8, False)
    for i in range(8):
        set_fn(8, size - 1 - i, False)
        set_fn(size - 1 - i, 8, False)
    set_fn(size - 8, 8, True)

    return grid, is_func


def _format_bits_m(mask_id: int) -> int:
    # ECC Level M format indicator is 00
    data = (0b00 << 3) | (mask_id & 0x7)
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _write_format_bits(grid: list[list[bool]], size: int, mask_id: int) -> None:
    fmt = _format_bits_m(mask_id)
    # Bit 14 (MSB) -> Bit 0 (LSB)
    coords_a = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_b = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for i in range(15):
        bit = bool((fmt >> (14 - i)) & 1)
        ra, ca = coords_a[i]
        rb, cb = coords_b[i]
        grid[ra][ca] = bit
        grid[rb][cb] = bit


def _mask_bit(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _penalty_score(grid: list[list[bool]], size: int) -> int:
    score = 0
    # Rule 1: 5+ consecutive same-color modules in rows/cols
    for r in range(size):
        run = 1
        for c in range(1, size):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(size):
        run = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)

    # Rule 2: 2x2 same-color blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3

    # Rule 3: finder-like 1:1:3:1:1 patterns
    p1 = (True, False, True, True, True, False, True, False, False, False, False)
    p2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = grid[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == p1 or seg == p2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(grid[r + k][c] for k in range(11))
            if seg == p1 or seg == p2:
                score += 40

    # Rule 4: dark/light balance
    dark = sum(1 for row in grid for v in row if v)
    pct = (dark * 100) / float(size * size)
    score += int(abs(pct - 50.0) // 5.0) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode a UTF-8 string into an ISO/IEC 18004 Level-M QR boolean matrix."""
    payload = str(text or "").encode("utf-8")
    if not payload:
        raise ValueError("Cannot encode empty QR payload.")
    version = _select_version(len(payload))
    size = 17 + 4 * version
    codewords = _encode_codewords(payload, version)
    _, _, _, align = _VERSION_SPECS[version]
    base_grid, is_func = _place_function_patterns(size, align)

    # Place data + ECC bits in standard upward/downward 2-column zigzag
    bit_stream: list[bool] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append(bool((cw >> shift) & 1))

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    base_grid[r][c] = bit_stream[bit_idx] if bit_idx < len(bit_stream) else False
                    bit_idx += 1
        col -= 2
        upward = not upward

    # Evaluate all 8 masks and pick lowest ISO penalty score
    best_grid: list[list[bool]] | None = None
    best_score = 10**9
    for mask_id in range(8):
        cand = [
            [
                (not base_grid[r][c]) if (not is_func[r][c] and _mask_bit(mask_id, r, c)) else base_grid[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        _write_format_bits(cand, size, mask_id)
        sc = _penalty_score(cand, size)
        if sc < best_score:
            best_score = sc
            best_grid = cand

    assert best_grid is not None
    return best_grid


def render_qr_svg(text: str, *, quiet_zone: int = 4, dark_color: str = "#0b1220", light_color: str = "#ffffff") -> str:
    """Render an ISO/IEC 18004 QR code as a crisp, self-contained inline SVG string."""
    mat = encode_qr_matrix(text)
    size = len(mat)
    vb = size + 2 * quiet_zone
    parts: list[str] = []
    for r, row in enumerate(mat):
        y = r + quiet_zone
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                run = c - start
                parts.append(f"M{start + quiet_zone} {y}h{run}v1h-{run}z")
            else:
                c += 1
    path_d = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'shape-rendering="crispEdges" role="img" aria-label="Wi-Fi Pairing QR Code">'
        f'<rect width="{vb}" height="{vb}" fill="{light_color}"/>'
        f'<path d="{path_d}" fill="{dark_color}"/>'
        f"</svg>"
    )
