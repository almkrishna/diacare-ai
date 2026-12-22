"""The built-in QR generator (diacare/services/qr.py).

The reference values below were produced by this generator and then checked two independent ways on
2026-12-22, in a throwaway environment so that neither tool became a dependency of the project:

* every grid was compared with the output of the 'qrcode' Python package (same text, byte mode, level M,
  same mask): identical module for module, for 31 texts covering versions 1 to 10;
* every grid was rendered as a picture and read back with the zxing-cpp decoder: the original text came out.

So a change that alters any of these grids is a change away from verified output.
"""
import hashlib
import re
import unittest

from diacare.services import qr

# text -> (version, mask the generator picks, first 16 hex digits of the SHA-256 of the grid as 0/1 text)
REFERENCE = {
    "A": (1, 3, "2092585037e9da56"),
    "http://192.168.1.44:8000": (2, 5, "03533897ab87022f"),
    "http://192.168.1.44:8000/app/DiaCare_AI.apk": (4, 4, "46d0eda256f8fced"),
    "http://192.168.43.1:8003/app/DiaCare_AI.apk": (4, 3, "03cadeecb3204760"),
    "http://10.0.0.7:8000/about#android-app": (3, 0, "6c7c6ab38d7ae279"),
    "DiaCare AI \u2013 \u0928\u092e\u0938\u094d\u0924\u0947 (UTF-8 text)": (4, 4, "bb2e3b82707e5fa4"),
}
FINDER = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]


def digest(grid):
    return hashlib.sha256("".join("1" if cell else "0" for row in grid for cell in row).encode()).hexdigest()[:16]


def version_of(grid):
    return (len(grid) - 17) // 4


class VerifiedOutput(unittest.TestCase):
    def test_grids_match_the_verified_reference(self):
        for text, (version, mask, expected) in REFERENCE.items():
            grid = qr.matrix(text)
            self.assertEqual(version_of(grid), version, text)
            self.assertEqual(digest(grid), expected, text)
            self.assertEqual(grid, qr.matrix(text, mask=mask), f"{text}: the picked mask changed")

    def test_same_text_gives_the_same_code(self):
        self.assertEqual(qr.matrix("http://192.168.1.44:8000"), qr.matrix("http://192.168.1.44:8000"))
        self.assertNotEqual(qr.matrix("http://192.168.1.44:8000"), qr.matrix("http://192.168.1.45:8000"))


class Structure(unittest.TestCase):
    def test_size_grows_with_the_text(self):
        # the largest text each version holds at level M, and one byte more
        limits = {1: 14, 2: 26, 3: 42, 4: 62, 5: 84, 6: 106, 7: 122, 8: 152, 9: 180, 10: 213}
        for version, most in limits.items():
            grid = qr.matrix("x" * most)
            self.assertEqual((version_of(grid), len(grid)), (version, 17 + 4 * version))
            self.assertTrue(all(len(row) == len(grid) for row in grid))
            if version < 10:
                self.assertEqual(version_of(qr.matrix("x" * (most + 1))), version + 1)

    def test_too_long_or_empty_text_is_refused(self):
        with self.assertRaises(ValueError):
            qr.matrix("x" * 214)
        with self.assertRaises(ValueError):
            qr.matrix("")
        self.assertEqual(version_of(qr.matrix("\u0928" * 71)), 10)      # 213 bytes of UTF-8, not 71
        with self.assertRaises(ValueError):
            qr.matrix("\u0928" * 72)

    def test_finder_patterns_timing_and_the_dark_module(self):
        for text in ("A", "x" * 60, "x" * 150, "x" * 213):
            grid = qr.matrix(text)
            size = len(grid)
            rows = ["".join("1" if c else "0" for c in row) for row in grid]
            for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
                self.assertEqual([rows[top + i][left:left + 7] for i in range(7)], FINDER, (text, top, left))
            # a light ring separates each finder from the data
            self.assertEqual(rows[7][:8], "0" * 8)
            self.assertEqual(rows[7][size - 8:], "0" * 8)
            self.assertEqual(rows[size - 8][:8], "0" * 8)
            # timing: alternating modules between the finders, on row 6 and on column 6
            self.assertEqual(rows[6][8:size - 8], ("10" * size)[:size - 16])
            self.assertEqual("".join(rows[y][6] for y in range(8, size - 8)), ("10" * size)[:size - 16])
            self.assertTrue(grid[size - 8][8], "the always-dark module")

    def test_format_information_is_valid_and_written_twice(self):
        for text in REFERENCE:
            grid = qr.matrix(text)
            size = len(grid)
            cell = lambda x, y: int(grid[y][x])                         # noqa: E731
            first = [cell(8, i) for i in range(6)] + [cell(8, 7), cell(8, 8), cell(7, 8)] + [cell(14 - i, 8) for i in range(9, 15)]
            second = [cell(size - 1 - i, 8) for i in range(8)] + [cell(8, size - 15 + i) for i in range(8, 15)]
            self.assertEqual(first, second, text)
            bits = sum(bit << i for i, bit in enumerate(first)) ^ 0x5412
            data = bits >> 10
            remainder = data
            for _ in range(10):
                remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
            self.assertEqual(bits & 0x3FF, remainder & 0x3FF, f"{text}: format check bits")
            self.assertEqual(data >> 3, 0, "error-correction level M")
            self.assertEqual(data & 7, REFERENCE[text][1], "mask number")

    def test_every_mask_gives_a_different_valid_layout(self):
        grids = [qr.matrix("http://192.168.1.44:8000/app/DiaCare_AI.apk", mask=m) for m in range(8)]
        self.assertEqual(len({digest(g) for g in grids}), 8)


class Picture(unittest.TestCase):
    def test_svg_is_black_on_white_with_a_quiet_border(self):
        text = "http://192.168.1.44:8000/app/DiaCare_AI.apk"
        svg = qr.svg(text)
        size = len(qr.matrix(text)) + 8                                  # four light modules on every side
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn(f'viewBox="0 0 {size} {size}"', svg)
        self.assertIn(f'<rect width="{size}" height="{size}" fill="#ffffff"/>', svg)
        self.assertIn('fill="#000000"', svg)
        self.assertNotIn("style=", svg, "the page's content policy forbids inline styles")
        self.assertNotIn("<script", svg)

    def test_svg_draws_exactly_the_dark_modules(self):
        text = "http://10.0.0.7:8000/about#android-app"
        grid = qr.matrix(text)
        drawn = set()
        for x, y, width in re.findall(r"M(\d+),(\d+)h(\d+)v1h-\d+z", qr.svg(text)):
            for i in range(int(width)):
                drawn.add((int(x) + i - 4, int(y) - 4))
        expected = {(x, y) for y, row in enumerate(grid) for x, cell in enumerate(row) if cell}
        self.assertEqual(drawn, expected)


class ConsoleText(unittest.TestCase):
    """The code drawn with half-block characters in the black window of start_pc_and_phone.bat."""
    TEXT = "http://192.168.1.44:8000/app/DiaCare_AI.apk"

    def modules_from(self, lines, colour):
        """Read the dark modules back out of the console text, two rows per line."""
        ink = {"\u2588": (True, True), "\u2580": (True, False), "\u2584": (False, True), " ": (False, False)}
        rows = []
        for line in lines:
            if colour:
                self.assertTrue(line.startswith("\x1b[30;107m") and line.endswith("\x1b[0m"), "black on white, then reset")
                line = line[len("\x1b[30;107m"):-len("\x1b[0m")]
            top, bottom = [], []
            for char in line:
                upper, lower = ink[char]
                if not colour:          # without colour codes the light modules are the ones drawn
                    upper, lower = not upper, not lower
                top.append(upper)
                bottom.append(lower)
            rows += [top, bottom]
        return rows

    def test_both_drawings_show_exactly_the_code_with_a_light_border(self):
        grid = qr.matrix(self.TEXT)
        border = 3
        for colour in (True, False):
            lines = qr.terminal(self.TEXT, border=border, colour=colour)
            rows = self.modules_from(lines, colour)
            size = len(grid) + 2 * border
            self.assertEqual(len(lines), (size + 1) // 2)
            self.assertTrue(all(len(row) == size for row in rows))
            for y in range(size):
                for x in range(size):
                    inside = border <= x < size - border and border <= y < size - border
                    expected = grid[y - border][x - border] if inside else False
                    self.assertEqual(rows[y][x], expected, (colour, x, y))
            # an odd height leaves one half row at the bottom: it must be light, as part of the border
            self.assertFalse(any(any(row) for row in rows[size:]))

    def test_plain_drawing_has_no_colour_codes(self):
        self.assertNotIn("\x1b", "".join(qr.terminal(self.TEXT, colour=False)))


if __name__ == "__main__":
    unittest.main()
