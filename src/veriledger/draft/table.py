"""Shows a quoted row of a filing with the headings of its columns, and names a number by its row.

A row alone says little: "155,237 | 128,528 | 109,433". The headings are taken from the lines above it as the
filing prints them. They count only if a second look agrees: `reading.read`, which the auditor uses to find
the year of a number, has to come to the same year for each column. Otherwise the page says that they couldn't
be read. Nothing is guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..models import Citation, Fact, Snippet
from ..parse import Snapshot
from ..reading import read, years_in

LOOK_BACK = 80  # lines above a row, at most
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_AMOUNT = re.compile(r"[$€£(\s−-]*\d[\d,]*(?:\.\d+)?[)%\s]*|[—–-]+%?|\$\s*[—–-]+")
_FOOTNOTE = re.compile(r"\((?:[a-z]{1,2}|\*+|[ivx]+)\)|[*†‡]+", re.IGNORECASE)
_NOT_READ = "The column headings of this table couldn't be read reliably, so the years aren't shown."


@dataclass
class Row:
    label: str
    cells: list[str]
    used: list[int] = field(default_factory=list)  # the columns that hold a number of the sum


@dataclass
class Table:
    """Rows of one table in a filing, under one line of headings."""

    rows: list[Row]
    corner: str = ""  # what the filing prints beside the headings: "Year Ended June 30,"
    heads: list[str] | None = None
    problem: str | None = None

    def as_text(self) -> str:
        lines = [" | ".join([row.label, *row.cells]) for row in self.rows]
        return "\n".join([" | ".join([self.corner, *self.heads]), *lines] if self.heads else lines)


@dataclass
class Wanted:
    """A number of the sum: its size, and the years it may belong to (none if that isn't known)."""

    value: Decimal
    years: set[int]


def tables(citation: Citation, snapshot: Snapshot, numbers: list[Wanted]) -> list[Table]:
    """The rows that a verified quote touches, whole and with their headings. Empty for a sentence."""
    if citation.start is None or citation.end is None:
        return []
    text = snapshot.text(citation.accession)
    start = text.rfind("\n", 0, citation.start) + 1
    end = text.find("\n", citation.end)
    lines = [line for line in text[start : end if end >= 0 else len(text)].split("\n") if line.strip()]
    if not lines or not all(" | " in line for line in lines):
        return []
    above = text[:start].split("\n")[-LOOK_BACK - 1 :]
    facts = [fact for fact in snapshot.facts(_cik(citation.accession, snapshot)) if fact.accession ==
             citation.accession]  # fmt: skip
    found: list[Table] = []
    at = start
    for line in lines[:8]:
        at = text.index(line, at)
        row, table = _split(line), _headings(line, above)
        if only_headings(line):
            above = [*above, line]  # the quote holds the headings themselves
            continue
        # The same facts and the same rules as in the auditor's own look at the year.
        place = Snippet(accession=citation.accession, section="", chunk_id="", start=at, end=at + len(line),
                        text=line, score=0)  # fmt: skip
        if table.heads and not _confirmed(row, table, place, text, facts):
            table = Table([], problem=_NOT_READ)
        row.used = _used(row, table.heads, numbers)
        if table.heads and _contradicts(row, table.heads, numbers):
            table = Table([], problem=_NOT_READ)
        if found and (found[-1].corner, found[-1].heads) == (table.corner, table.heads):
            found[-1].rows.append(row)
        else:
            table.rows = [row]
            found.append(table)
        above = [*above, line]
        at += len(line)
    return found


def _cik(accession: str, snapshot: Snapshot) -> int:
    return snapshot.filing(accession).cik


def _split(line: str) -> Row:
    first, *cells = (" ".join(cell.split()) for cell in line.split(" | "))
    return Row(first, [cell for cell in cells if cell and not _FOOTNOTE.fullmatch(cell)])


def _headings(line: str, above: list[str]) -> Table:
    """The nearest headings over a row, as printed. Names of columns may stand under a line with the years."""
    width, names, period = len(_split(line).cells), None, ""
    nothing = Table([], problem=_NOT_READ)
    for up in range(len(above) - 1, -1, -1):
        text = " ".join(above[up].split())
        if not text:
            continue
        if " | " not in text:
            if len(text) > 150:
                return nothing  # a paragraph: the table began below it
            if names and _names_period(text):
                return Table([], text, names)  # one year for all columns
            if not names and not period and _names_period(text):
                period = text  # it may also stand between the names and the rows
            continue
        head = _split(above[up])
        if any(_AMOUNT.fullmatch(cell) and not _is_year(cell) for cell in head.cells):
            continue  # another row of figures
        bare = _only_dates(head.label)
        cells = [head.label, *head.cells] if bare else head.cells
        corner = "" if bare else head.label
        if any(years_in(cell) for cell in cells):
            if names and len(cells) != width:
                if width % len(cells):
                    return nothing
                each = width // len(cells)
                return Table([], corner, [f"{cells[n // each]} {name}" for n, name in enumerate(names)])
            if names:
                return Table([], corner, [f"{y} {n}" for y, n in zip(cells, names, strict=True)])
            return Table([], corner, cells) if len(cells) == width else nothing
        if names is None and width in (len(cells), len(cells) + 1):
            names = cells if len(cells) == width else [head.label, *cells]
            if period:
                return Table([], period, names)
            if years_in(corner):
                return Table([], corner, names)
    return nothing


def _is_year(cell: str) -> bool:
    return bool(re.fullmatch(r"(?:19|20)\d\d", cell))


def _only_dates(text: str) -> bool:
    rest = re.sub(r"[A-Z][a-z]{2,8}\.? \d{1,2}, (?:19|20)\d\d|\b(?:19|20)\d\d\b", "", text)
    return bool(years_in(text)) and not re.search(r"\w", rest)


def only_headings(quote: str) -> bool:
    """Whether a quote holds nothing but years over columns."""
    cells = [cell for line in quote.split("\n") for cell in _split(line).cells]
    return bool(cells) and all(_is_year(cell) or _only_dates(cell) for cell in cells)


def _names_period(text: str) -> bool:
    """ "Fiscal Year Ended June 30, 2026", and no sentence or footnote that happens to name a year."""
    rest = re.sub(r"\(.*?\)|[\d,.:;]", " ", text)
    return len(set(years_in(text))) == 1 and len(rest.split()) <= 8 and not text.startswith("(")


def _confirmed(row: Row, table: Table, place: Snippet, text: str, facts: list[Fact]) -> bool:
    """The auditor's reader must give each number of the row the year that stands over it here."""
    single = set(years_in(table.corner))
    looked = 0
    for column, cell in enumerate(row.cells):
        number = NUMBER.search(cell)
        years = set(years_in(table.heads[column])) or single
        if not number or not years or "%" in cell:
            continue
        value = Decimal(number[0].replace(",", ""))
        if not value:
            continue
        # The same number may stand in two columns: the readings come in the order of the row.
        before = sum(_number(other) == value for other in row.cells[:column])
        found = [r for r in read(value, place, text, facts) if r.amount == value and r.label == row.label]
        if len(found) <= before or found[before].year not in years:
            return False
        looked += 1
    return looked > 0


def _number(cell: str) -> Decimal | None:
    found = NUMBER.search(cell)
    return Decimal(found[0].replace(",", "")) if found else None


def fits(shown: Decimal, value: Decimal) -> bool:
    return any(shown.scaleb(power) == value for power in (0, 3, 6, 9))


def _used(row: Row, heads: list[str] | None, numbers: list[Wanted]) -> list[int]:
    used = []
    for column, cell in enumerate(row.cells):
        shown = _number(cell)
        years = set(years_in(heads[column])) if heads else set()
        if shown and any(
            fits(shown, n.value) and (not years or not n.years or years & n.years) for n in numbers
        ):
            used.append(column)
    return used


def _contradicts(row: Row, heads: list[str], numbers: list[Wanted]) -> bool:
    """A number of the sum stands in this row, but only under a year that isn't its own."""
    return not row.used and bool(_used(row, None, numbers)) and any(years_in(head) for head in heads)


# ---------------------------------------------------------------- the name of a number
