"""Finds a quote in a filing and says what stands around it: the year of the column, the scale, the heading above.

This is code only. It tells a reader where a number stands, and marks what doesn't fit. It never changes a verdict.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from itertools import accumulate

from ..reading import years_in
from .table import _headings, _split

TOKEN = re.compile(r"(\(|-)?\s*\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*%?\s*(\))?")
_SCALE = re.compile(r"\b(?:in|\()\s*(thousands|millions|billions)\b|\((thousands|millions|billions)\)", re.I)
_AFTER = re.compile(r"\s*(thousand|million|billion)\b", re.I)
_POWER = {"thousand": 3, "million": 6, "billion": 9}
UP_TO = 60  # lines above a row in which its scale may be named


def flat(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[\s|]+", " ", re.sub(r"[‐‑‒–—−]", "-", text)).strip()


def tokens(text: str) -> list[tuple[Decimal, bool, int]]:
    """Every number of a text: its size, whether it is in brackets or has a minus, and where it ends."""
    found = []
    for match in TOKEN.finditer(text):
        before = text[: match.start()][-1:]
        minus = bool(match[1] == "(" and match[3]) or (match[1] == "-" and not before.isalnum())
        digits = match[2].replace(",", "").rstrip(".")
        found.append((Decimal(digits), minus, match.end()))
    return found


@dataclass
class Spot:
    """Where one number of a sum stands."""

    file: str
    line: int  # counted from 1
    row: str = ""  # the label of the row
    heading: str = ""  # the nearest heading above it
    years: list[int] = field(default_factory=list)  # of its column, if the headings could be read
    column: str = ""
    power: int | None = None  # 6 for millions
    minus: bool = False
    times: int = 1  # how often the quote stands in this filing
    marks: list[str] = field(default_factory=list)


class Source:
    """One filing, searchable without regard to spaces and the kind of quotation mark."""

    def __init__(self, name: str, text: str):
        self.name = name
        self.lines = [line for line in text.split("\n") if line.strip()]
        flats = [flat(line) for line in self.lines]
        self.flat = " ".join(flats)
        self.starts = [0, *accumulate(len(one) + 1 for one in flats)][:-1]

    def _line(self, at: int) -> int:
        return bisect.bisect_right(self.starts, at) - 1

    def hits(self, quote: str) -> list[tuple[int, int]]:
        """First and last line of every place where the quote stands, from word to word."""
        body, found, at = flat(quote), [], -1
        while body and (at := self.flat.find(body, at + 1)) >= 0 and len(found) < 50:
            left, right = self.flat[at - 1 : at], self.flat[at + len(body) : at + len(body) + 1]
            cut = (body[0].isalnum() and left.isalnum()) or (body[-1].isalnum() and right.isalnum())
            if not cut:
                found.append((self._line(at), self._line(at + len(body) - 1)))
        return found

    def heading(self, line: int) -> str:
        for up in range(line - 1, max(line - UP_TO, -1), -1):
            text = self.lines[up].strip()
            if (
                " | " not in text
                and len(text) <= 70
                and re.search(r"[A-Za-z]{3}", text)
                and not text.endswith(".")
            ):
                if (
                    not years_in(text)
                    and not _SCALE.search(text)
                    and not re.match(r"(?:fiscal )?year ended", text, re.I)
                ):
                    return text
        return ""

    def power(self, line: int) -> int | None:
        for up in range(line, max(line - UP_TO, -1), -1):
            found = _SCALE.search(self.lines[up])
            if found:
                return _POWER[(found[1] or found[2]).lower().rstrip("s")]
        return None

    def spot(self, value: Decimal, quote: str) -> Spot | None:
        """The place of a number in a quote. None if the quote or the number isn't there."""
        places = self.hits(quote)
        inside = {size for size, _, _ in tokens(flat(quote))}
        if not places or abs(value) not in inside:
            return None
        first, last = places[0]
        for line in range(first, last + 1):
            text = self.lines[line]
            here = [one for one in tokens(flat(text)) if one[0] == abs(value)]
            if not here:
                continue
            spot = Spot(self.name, line + 1, heading=self.heading(line), minus=here[0][1], times=len(places))
            if " | " not in text:
                after = _AFTER.match(flat(text)[here[0][2] :])
                spot.power = _POWER[after[1].lower()] if after else None
                spot.row = text.strip()[:90]
                return spot
            row = _split(text)
            spot.row, spot.power = row.label, self.power(line)
            columns = [
                n for n, cell in enumerate(row.cells) if any(t[0] == abs(value) for t in tokens(flat(cell)))
            ]
            table = _headings(text, self.lines[max(line - 80, 0) : line])
            if table.heads and columns:
                spot.column = " / ".join(table.heads[n] for n in columns)
                years = [year for n in columns for year in years_in(table.heads[n])]
                spot.years = sorted(set(years or years_in(table.corner)))
            return spot
        return None

    def others(self, shown: Decimal, decimals: int, line: int) -> list[str]:
        """Where the printed figure stands instead: in the same row, or in a row of the same name."""
        label = _split(self.lines[line]).label
        found = []
        for at, text in enumerate(self.lines):
            if " | " not in text or _split(text).label != label:
                continue
            row, table = _split(text), _headings(text, self.lines[max(at - 80, 0) : at])
            for n, cell in enumerate(row.cells):
                if any(same(size, shown, decimals) for size, _, _ in tokens(flat(cell))):
                    head = f", column {table.heads[n]}" if table.heads else ""
                    above = self.heading(at)
                    found.append(f"{label}{f' under {above}' if above else ''}{head}")
        return list(dict.fromkeys(found))[:3]


def same(size: Decimal, shown: Decimal, decimals: int) -> bool:
    step = Decimal(1).scaleb(-decimals)
    return (
        any((size / 10**power).quantize(step, ROUND_HALF_UP) == shown for power in (0, 3, 6)) and shown != 0
    )
