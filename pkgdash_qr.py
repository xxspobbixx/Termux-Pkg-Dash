#!/usr/bin/env python3
"""
PkgDash QR-Code – Erzeugung in reinem Python (nur Standardbibliothek).

Byte-Modus, Fehlerkorrektur-Level M, Versionen 1–10 (bis 213 Bytes,
reicht für URLs). Ausgabe als SVG-String oder Matrix.
"""
from __future__ import annotations

# (EC-Codewörter pro Block, [(Blockanzahl, Daten-Codewörter pro Block), ...])
_EC_TABLE_M = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_ALIGNMENT = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30],
    6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46],
    10: [6, 28, 50],
}
_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}

# Galois-Feld GF(256) mit Primitivpolynom x^8+x^4+x^3+x^2+1 (0x11D)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list:
    poly = [1]
    for i in range(degree):
        poly = _poly_mul(poly, [1, _EXP[i]])
    return poly


def _poly_mul(p: list, q: list) -> list:
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        for j, b in enumerate(q):
            out[i + j] ^= _gf_mul(a, b)
    return out


def _rs_ec(data: list, degree: int) -> list:
    gen = _rs_generator(degree)
    res = [0] * degree
    for byte in data:
        factor = byte ^ res.pop(0)
        res.append(0)
        for i in range(degree):
            res[i] ^= _gf_mul(gen[i + 1], factor)
    return res


def _data_capacity(version: int) -> int:
    return sum(count * size for count, size in _EC_TABLE_M[version][1])


def _choose_version(nbytes: int) -> int:
    for v in range(1, 11):
        header_bits = 4 + (8 if v <= 9 else 16)
        if header_bits + nbytes * 8 <= _data_capacity(v) * 8:
            return v
    raise ValueError("Text zu lang für QR-Code (max. 213 Bytes)")


def _encode_data(data: bytes, version: int) -> list:
    capacity = _data_capacity(version)
    bits = []

    def put(value: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((value >> i) & 1)

    put(0b0100, 4)  # Byte-Modus
    put(len(data), 8 if version <= 9 else 16)
    for b in data:
        put(b, 8)
    # Terminator + Byte-Ausrichtung + Füllbytes
    put(0, min(4, capacity * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        codewords.append(byte)
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) < capacity:
        codewords.append(pad[i % 2])
        i += 1
    return codewords


def _interleave(codewords: list, version: int) -> list:
    ec_len, groups = _EC_TABLE_M[version]
    blocks = []
    pos = 0
    for count, size in groups:
        for _ in range(count):
            block = codewords[pos:pos + size]
            pos += size
            blocks.append((block, _rs_ec(block, ec_len)))
    out = []
    max_data = max(len(b[0]) for b in blocks)
    for i in range(max_data):
        for data, _ec in blocks:
            if i < len(data):
                out.append(data[i])
    for i in range(ec_len):
        for _data, ec in blocks:
            out.append(ec[i])
    return out


def _format_bits(mask: int) -> int:
    # EC-Level M = 00, dann 3 Masken-Bits; BCH(15,5), Generator 0x537
    data = (0b00 << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _mask_bit(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return (r * c) % 2 + (r * c) % 3 == 0
    if mask == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


class _Matrix:
    def __init__(self, version: int):
        self.version = version
        self.size = version * 4 + 17
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.reserved = [[False] * self.size for _ in range(self.size)]
        self._draw_function_patterns()

    def _set(self, r: int, c: int, dark: bool, reserve: bool = True) -> None:
        if 0 <= r < self.size and 0 <= c < self.size:
            self.modules[r][c] = dark
            if reserve:
                self.reserved[r][c] = True

    def _draw_function_patterns(self) -> None:
        size = self.size
        # Timing
        for i in range(size):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        # Finder-Muster + Separatoren
        for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
            for dr in range(-1, 8):
                for dc in range(-1, 8):
                    r, c = r0 + dr, c0 + dc
                    if 0 <= r < size and 0 <= c < size:
                        dark = (0 <= dr <= 6 and dc in (0, 6)) or \
                               (0 <= dc <= 6 and dr in (0, 6)) or \
                               (2 <= dr <= 4 and 2 <= dc <= 4)
                        self._set(r, c, dark)
        # Alignment-Muster
        centers = _ALIGNMENT[self.version]
        for r in centers:
            for c in centers:
                if (r == centers[0] and c == centers[0]) or \
                   (r == centers[0] and c == centers[-1]) or \
                   (r == centers[-1] and c == centers[0]):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        self._set(r + dr, c + dc,
                                  max(abs(dr), abs(dc)) != 1)
        # Format-Info-Bereiche reservieren (Werte kommen mit der Maske)
        for i in range(9):
            self.reserved[8][i] = True
            self.reserved[i][8] = True
        for i in range(8):
            self.reserved[8][size - 1 - i] = True
            self.reserved[size - 1 - i][8] = True
        self._set(size - 8, 8, True)  # dunkles Modul
        # Versions-Info ab Version 7
        if self.version >= 7:
            bits = _version_bits(self.version)
            for i in range(18):
                bit = ((bits >> i) & 1) == 1
                self._set(i // 3, size - 11 + i % 3, bit)
                self._set(size - 11 + i % 3, i // 3, bit)

    def place_data(self, codewords: list, mask: int) -> None:
        bits = []
        for byte in codewords:
            for i in range(7, -1, -1):
                bits.append((byte >> i) & 1)
        bits.extend([0] * _REMAINDER_BITS[self.version])
        idx = 0
        upward = True
        col = self.size - 1
        while col > 0:
            if col == 6:
                col -= 1
            rows = range(self.size - 1, -1, -1) if upward else range(self.size)
            for r in rows:
                for c in (col, col - 1):
                    if not self.reserved[r][c]:
                        bit = bits[idx] if idx < len(bits) else 0
                        idx += 1
                        if _mask_bit(mask, r, c):
                            bit ^= 1
                        self.modules[r][c] = bool(bit)
            upward = not upward
            col -= 2

    def draw_format(self, mask: int) -> None:
        bits = _format_bits(mask)
        size = self.size

        def bit(i: int) -> bool:
            return ((bits >> i) & 1) == 1

        # Erste Kopie (oben links): Zeile 8 = Bits 14..9,8,7; Spalte 8 = Bits 0..6
        for c in range(6):
            self.modules[8][c] = bit(14 - c)
        self.modules[8][7] = bit(8)
        self.modules[8][8] = bit(7)
        self.modules[7][8] = bit(6)
        for r in range(6):
            self.modules[r][8] = bit(r)
        # Zweite Kopie (geteilt): Zeile 8 rechts = Bits 7..0,
        # Spalte 8 unten (unter dem dunklen Modul) = Bits 8..14
        for i in range(8):
            self.modules[8][size - 8 + i] = bit(7 - i)
        for i in range(7):
            self.modules[size - 7 + i][8] = bit(8 + i)
        self.modules[size - 8][8] = True


def _penalty(modules: list) -> int:
    size = len(modules)
    score = 0
    lines = [row[:] for row in modules]
    lines += [[modules[r][c] for r in range(size)] for c in range(size)]
    # Regel 1: Läufe gleicher Farbe ab Länge 5
    for line in lines:
        run_color = line[0]
        run_len = 1
        for cell in line[1:]:
            if cell == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color, run_len = cell, 1
        if run_len >= 5:
            score += 3 + (run_len - 5)
    # Regel 2: 2x2-Blöcke
    for r in range(size - 1):
        for c in range(size - 1):
            if modules[r][c] == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3
    # Regel 3: finder-ähnliche Muster
    pattern_a = [True, False, True, True, True, False, True, False, False, False, False]
    pattern_b = [False, False, False, False, True, False, True, True, True, False, True]
    for line in lines:
        for i in range(size - 10):
            window = line[i:i + 11]
            if window == pattern_a or window == pattern_b:
                score += 40
    # Regel 4: Anteil dunkler Module
    dark = sum(sum(1 for cell in row if cell) for row in modules)
    total = size * size
    percent = dark * 100 // total
    lower = (percent // 5) * 5
    upper = lower + 5
    score += min(abs(lower - 50), abs(upper - 50)) // 5 * 10
    return score


def qr_matrix(text: str) -> list:
    """Gibt die QR-Matrix als Liste von Listen (True = dunkel) zurück."""
    data = text.encode("utf-8")
    if not data:
        raise ValueError("Leerer Text")
    version = _choose_version(len(data))
    codewords = _interleave(_encode_data(data, version), version)
    best = None
    best_score = None
    for mask in range(8):
        m = _Matrix(version)
        m.place_data(codewords, mask)
        m.draw_format(mask)
        score = _penalty(m.modules)
        if best_score is None or score < best_score:
            best, best_score = m.modules, score
    return best


def qr_svg(text: str, scale: int = 8, border: int = 4) -> str:
    """QR-Code als eigenständiges SVG (weißer Hintergrund, schwarze Module)."""
    modules = qr_matrix(text)
    size = len(modules)
    dim = (size + border * 2) * scale
    rects = []
    for r, row in enumerate(modules):
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                x = (start + border) * scale
                y = (r + border) * scale
                w = (c - start) * scale
                rects.append(f'<rect x="{x}" y="{y}" width="{w}" height="{scale}"/>')
            else:
                c += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
            f'viewBox="0 0 {dim} {dim}"><rect width="{dim}" height="{dim}" fill="#ffffff"/>'
            f'<g fill="#000000">{"".join(rects)}</g></svg>')
