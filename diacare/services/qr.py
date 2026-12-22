"""QR codes in plain Python: no library, so nothing extra has to be downloaded.

Used for one job: a code on the sign-in page that a phone scans to download the Android app from
this computer. It therefore only does what that needs: text as bytes, error-correction level M
(about 15 % of the code may be unreadable), versions 1 to 10, which is up to 213 bytes.

The steps are the ones in the QR standard (ISO/IEC 18004):
    1. turn the text into data codewords (mode, length, bytes, padding);
    2. split them into blocks and add Reed-Solomon error-correction codewords to each;
    3. draw the fixed patterns (finders, timing, alignment) and lay the codewords out in a zigzag;
    4. try the eight masks and keep the one that scores best, then write the format information.

tests/test_qr.py holds reference results that were checked against an independent encoder and read
back with an independent decoder.
"""
from __future__ import annotations

from functools import lru_cache

MAX_VERSION = 10
MAX_BYTES = 213
# Error-correction level M. Index = version; [0] is unused.
_ECC_PER_BLOCK = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26]
_BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5]
_FORMAT_BITS_M = 0


# ------------------------------------------------------------------ sizes
def _raw_modules(version: int) -> int:
    """Modules available for data and error correction, after the fixed patterns."""
    result = (16 * version + 128) * version + 64
    if version >= 2:
        aligns = version // 7 + 2
        result -= (25 * aligns - 10) * aligns - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version: int) -> int:
    return _raw_modules(version) // 8 - _ECC_PER_BLOCK[version] * _BLOCKS[version]


def _capacity(version: int) -> int:
    """Bytes of text that fit: the data codewords less the mode and the length field."""
    return (_data_codewords(version) * 8 - 4 - (16 if version >= 10 else 8)) // 8


def _alignment_positions(version: int) -> list[int]:
    if version == 1:
        return []
    count = version // 7 + 2
    step = (version * 4 + count * 2 + 1) // (count * 2 - 2) * 2
    size = version * 4 + 17
    return sorted([6] + [size - 7 - i * step for i in range(count - 1)])


# ------------------------------------------------------------------ Reed-Solomon over GF(256)
def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for value in data:
        factor = value ^ result.pop(0)
        result.append(0)
        for i, coefficient in enumerate(divisor):
            result[i] ^= _gf_mul(coefficient, factor)
    return result


# ------------------------------------------------------------------ steps 1 and 2: codewords
def _data(payload: bytes, version: int) -> list[int]:
    capacity_bits = _data_codewords(version) * 8
    bits: list[int] = []

    def put(value: int, length: int) -> None:
        bits.extend((value >> i) & 1 for i in reversed(range(length)))

    put(0b0100, 4)                                      # byte mode
    put(len(payload), 16 if version >= 10 else 8)
    for byte in payload:
        put(byte, 8)
    put(0, min(4, capacity_bits - len(bits)))           # terminator
    put(0, -len(bits) % 8)                              # up to a whole byte
    pad = 0xEC
    while len(bits) < capacity_bits:                    # the standard's two alternating pad bytes
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    return [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]


def _with_error_correction(data: list[int], version: int) -> list[int]:
    blocks_count, ecc_len = _BLOCKS[version], _ECC_PER_BLOCK[version]
    raw = _raw_modules(version) // 8
    short_blocks = blocks_count - raw % blocks_count
    short_len = raw // blocks_count
    divisor = _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(blocks_count):
        part = data[k:k + short_len - ecc_len + (0 if i < short_blocks else 1)]
        k += len(part)
        ecc = _rs_remainder(part, divisor)
        if i < short_blocks:
            part = part + [0]                           # placeholder so that all blocks have one length
        blocks.append(part + ecc)
    out = []
    for i in range(len(blocks[0])):                     # interleave: first codeword of every block, then the second ...
        for j, block in enumerate(blocks):
            if i != short_len - ecc_len or j >= short_blocks:
                out.append(block[i])
    return out


# ------------------------------------------------------------------ steps 3 and 4: the grid
def _mask_bit(mask: int, x: int, y: int) -> bool:
    if mask == 0:
        return (x + y) % 2 == 0
    if mask == 1:
        return y % 2 == 0
    if mask == 2:
        return x % 3 == 0
    if mask == 3:
        return (x + y) % 3 == 0
    if mask == 4:
        return (x // 3 + y // 2) % 2 == 0
    if mask == 5:
        return x * y % 2 + x * y % 3 == 0
    if mask == 6:
        return (x * y % 2 + x * y % 3) % 2 == 0
    return ((x + y) % 2 + x * y % 3) % 2 == 0


def _penalty(grid: list[list[bool]]) -> int:
    """How hard a grid is to scan, by the standard's four rules. Lower is better."""
    size = len(grid)
    score = 0
    lines = [row for row in grid] + [[grid[y][x] for y in range(size)] for x in range(size)]
    for line in lines:
        run_colour, run = line[0], 1
        for cell in line[1:]:                           # rule 1: runs of five or more of one colour
            if cell == run_colour:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run_colour, run = cell, 1
        text = "".join("1" if cell else "0" for cell in line)
        for pattern in ("10111010000", "00001011101"):  # rule 3: looks like a finder pattern
            start = text.find(pattern)
            while start != -1:
                score += 40
                start = text.find(pattern, start + 1)
    for y in range(size - 1):                           # rule 2: 2x2 blocks of one colour
        for x in range(size - 1):
            if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                score += 3
    dark = sum(sum(row) for row in grid)                # rule 4: far from half dark
    total = size * size
    score += ((abs(dark * 20 - total * 10) + total - 1) // total - 1) * 10
    return score


def _build(payload: bytes, version: int, forced_mask: int | None) -> list[list[bool]]:
    size = version * 4 + 17
    grid = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def mark(x: int, y: int, dark: bool) -> None:
        grid[y][x] = dark
        fixed[y][x] = True

    for i in range(size):                               # timing patterns
        mark(6, i, i % 2 == 0)
        mark(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):   # finder patterns with their light border
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    mark(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    positions = _alignment_positions(version)
    last = len(positions) - 1
    for i, cx in enumerate(positions):                  # alignment patterns, except under the finders
        for j, cy in enumerate(positions):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    mark(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def format_bits(mask: int) -> None:
        data = _FORMAT_BITS_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 != 0            # noqa: E731
        for i in range(6):
            mark(8, i, bit(i))
        mark(8, 7, bit(6))
        mark(8, 8, bit(7))
        mark(7, 8, bit(8))
        for i in range(9, 15):
            mark(14 - i, 8, bit(i))
        for i in range(8):
            mark(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            mark(8, size - 15 + i, bit(i))
        mark(8, size - 8, True)                         # the module that is always dark

    format_bits(0)                                      # reserves the area; the real value comes later
    if version >= 7:                                    # version information, twice
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = version << 12 | rem
        for i in range(18):
            dark = (bits >> i) & 1 != 0
            a, b = size - 11 + i % 3, i // 3
            mark(a, b, dark)
            mark(b, a, dark)

    codewords = _with_error_correction(_data(payload, version), version)
    i = 0
    right = size - 1
    while right >= 1:                                   # two-column zigzag from the bottom right
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = (right + 1) & 2 == 0
                y = size - 1 - vert if upward else vert
                if not fixed[y][x] and i < len(codewords) * 8:
                    grid[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 != 0
                    i += 1
        right -= 2

    def apply(mask: int) -> None:
        for y in range(size):
            for x in range(size):
                if not fixed[y][x] and _mask_bit(mask, x, y):
                    grid[y][x] = not grid[y][x]

    best_mask, best_score = forced_mask, None
    if forced_mask is None:
        for mask in range(8):
            apply(mask)
            format_bits(mask)
            score = _penalty(grid)
            if best_score is None or score < best_score:
                best_mask, best_score = mask, score
            apply(mask)                                 # the same mask again undoes it
    apply(best_mask)
    format_bits(best_mask)
    return grid


# ------------------------------------------------------------------ public
def matrix(text: str, mask: int | None = None) -> list[list[bool]]:
    """The code as rows of True (dark) and False (light), without the quiet border."""
    payload = text.encode("utf-8")
    if not payload:
        raise ValueError("Nothing to put in the QR code.")
    if len(payload) > MAX_BYTES:
        raise ValueError(f"Too long for this QR generator: {len(payload)} bytes, at most {MAX_BYTES}.")
    version = next(v for v in range(1, MAX_VERSION + 1) if len(payload) <= _capacity(v))
    return _build(payload, version, mask)


def terminal(text: str, border: int = 3, colour: bool = True) -> list[str]:
    """The code as lines of text for a console window.

    Each line of text holds two rows of the code, using the half-block characters, so the modules
    come out roughly square in a console font.

    With ``colour`` the lines carry colour codes for black on white, so the code reads the same in
    a dark and in a light console. Without them (a console that does not understand colour codes)
    the light modules are drawn and the dark ones left empty, which gives a dark-on-light code in
    the usual dark console.
    """
    grid = matrix(text)
    inner = len(grid)
    size = inner + 2 * border

    def dark(x: int, y: int) -> bool:
        x, y = x - border, y - border
        return 0 <= x < inner and 0 <= y < inner and grid[y][x]

    lines = []
    for y in range(0, size, 2):
        cells = []
        for x in range(size):
            top, bottom = dark(x, y), dark(x, y + 1)
            if colour:      # black ink on a white cell
                cells.append("\u2588" if top and bottom else "\u2580" if top else "\u2584" if bottom else " ")
            else:           # light ink on the console's dark background: draw what is NOT dark
                cells.append(" " if top and bottom else "\u2584" if top else "\u2580" if bottom else "\u2588")
        row = "".join(cells)
        lines.append(f"\x1b[30;107m{row}\x1b[0m" if colour else row)
    return lines


@lru_cache(maxsize=32)
def svg(text: str, border: int = 4) -> str:
    """The code as an SVG picture: black on white with the quiet border scanners need.

    The colours are fixed on purpose. A QR code must stay dark-on-light in a dark theme too.
    """
    grid = matrix(text)
    size = len(grid) + 2 * border
    path = []
    for y, row in enumerate(grid):
        x = 0
        while x < len(row):
            if row[x]:
                start = x
                while x < len(row) and row[x]:
                    x += 1
                path.append(f"M{start + border},{y + border}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
            f'<rect width="{size}" height="{size}" fill="#ffffff"/><path d="{"".join(path)}" fill="#000000"/></svg>')
