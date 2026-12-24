"""Reads the snapshot: inline XBRL facts, company facts, plain text and sections. No network."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

from lxml import etree

from veriledger.models import Fact, Filing

IX = "{http://www.xbrl.org/2013/inlineXBRL}"
XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

BLOCKS = {"p", "div", "tr", "table", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "body", "hr"}
SKIPPED = {"script", "style", "head", "title"}
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
WORDS = {word: n for n, word in enumerate(ONES)} | {word: 10 * n for n, word in enumerate(TENS, 2)}
MULTIPLES = {"thousand": 10**3, "million": 10**6, "billion": 10**9}


class Section(NamedTuple):
    name: str
    start: int
    end: int


class ParseError(ValueError):
    """The filing says something that this parser can't read. Better an error than a wrong number."""


def parse_document(body: bytes) -> etree._Element:
    # sec.gov's web server adds its own <script> tags, which aren't valid XML; a filing can't hold any
    body = re.sub(rb"<script\b.*?</script\s*>", b"", body, flags=re.DOTALL | re.IGNORECASE)
    parser = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True, load_dtd=False)
    return etree.fromstring(body, parser)


# --- facts ---------------------------------------------------------------------------------------


def _number_words(text: str) -> int:
    """ "no", "twenty-one", "seven thousand", "two hundred and five"."""
    if text.lower() in ("no", "none", "nil"):
        return 0
    total = group = 0
    words = [w for w in re.split(r"[\s-]+", text.lower()) if w != "and"]
    for word in words:
        if word in ("a", "an"):
            group += 1
        elif word in WORDS:
            group += WORDS[word]
        elif word == "hundred":
            group *= 100
        elif word in MULTIPLES:
            total, group = total + group * MULTIPLES[word], 0
        else:
            raise ParseError(f"unknown number word {text!r}")
    return total + group


def read_number(text: str, fmt: str) -> Decimal:
    """What the filing prints, read by the rule its tag names. Sign and scale come later."""
    text = " ".join(text.split())
    kind = fmt.rsplit(":", 1)[-1].replace("-", "").lower()
    if kind in ("fixedzero", "zerodash", "numdash"):
        return Decimal(0)
    if kind == "numwordsen":
        return Decimal(_number_words(text))
    if kind == "numcommadecimal":
        text = text.replace(".", "").replace(" ", "").replace(",", ".")
    elif kind in ("", "numdotdecimal"):
        text = text.replace(",", "").replace(" ", "")
    else:
        raise ParseError(f"unknown number format {fmt!r}")
    if not re.fullmatch(r"\d*\.?\d+|\d+\.", text):
        raise ParseError(f"not a number: {text!r}")
    return Decimal(text)


def _plain(value: Decimal) -> Decimal:
    """Without an exponent: 120000000, not 1.2E+8. It is shown to people and models."""
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value


def _short(measure: str) -> str:
    return measure.strip().rsplit(":", 1)[-1]


def _units(root: etree._Element) -> dict[str, str]:
    units = {}
    for unit in root.iter(f"{XBRLI}unit"):
        divide = unit.find(f"{XBRLI}divide")
        if divide is None:
            parts = [unit.findall(f"{XBRLI}measure")]
        else:
            sides = ("unitNumerator", "unitDenominator")
            parts = [divide.findall(f"{XBRLI}{side}/{XBRLI}measure") for side in sides]
        units[unit.get("id")] = "/".join("*".join(_short(m.text) for m in part) for part in parts)
    return units


def _contexts(root: etree._Element) -> dict[str, tuple[date | None, date, dict[str, str]]]:
    contexts = {}
    for context in root.iter(f"{XBRLI}context"):
        period = context.find(f"{XBRLI}period")
        instant = period.findtext(f"{XBRLI}instant")
        start = None if instant else date.fromisoformat(period.findtext(f"{XBRLI}startDate").strip())
        end = date.fromisoformat((instant or period.findtext(f"{XBRLI}endDate")).strip())
        dimensions = {m.get("dimension"): m.text.strip() for m in context.iter(f"{XBRLDI}explicitMember")}
        for member in context.iter(f"{XBRLDI}typedMember"):
            dimensions[member.get("dimension")] = "".join(member.itertext()).strip()
        contexts[context.get("id")] = (start, end, dimensions)
    return contexts


def _precision(fact: Fact) -> float:
    return float("inf") if fact.decimals is None else fact.decimals


def inline_facts(root: etree._Element, accession: str, filed: date) -> list[Fact]:
    """Every number tagged in the filing, hidden ones included. The same fact is listed once.

    When a fact is printed twice with different rounding, the more precise one is kept.
    """
    units, contexts = _units(root), _contexts(root)
    best: dict[tuple, Fact] = {}
    for tag in root.iter(f"{IX}nonFraction"):
        if tag.get(XSI_NIL) in ("true", "1"):
            continue
        # a nested tag repeats the number of its parent, so the text of both is the same
        scale = int(tag.get("scale") or 0)
        value = _plain(read_number("".join(tag.itertext()), tag.get("format", "")).scaleb(scale))
        if tag.get("sign") == "-":
            value = -value
        start, end, dimensions = contexts[tag.get("contextRef")]
        stated = tag.get("decimals")
        fact = Fact(
            concept=tag.get("name"),
            value=value,
            unit=units[tag.get("unitRef")],
            scale=scale,
            decimals=None if stated in (None, "INF") else int(stated),
            start=start,
            end=end,
            dimensions=dimensions,
            accession=accession,
            filed=filed,
            source="inline",
        )
        key = (fact.concept, fact.unit, start, end, tuple(sorted(dimensions.items())))
        if key not in best or _precision(fact) > _precision(best[key]):
            best[key] = fact
    return list(best.values())


def cover_page(root: etree._Element) -> dict[str, str]:
    """The texts that describe the filing itself, such as dei:DocumentType."""
    tags = root.iter(f"{IX}nonNumeric")
    return {t.get("name"): "".join(t.itertext()).strip() for t in tags if t.get("name").startswith("dei:")}


def company_facts(body: bytes) -> list[Fact]:
    """The SEC's companyfacts file: whole-company figures of all filings, not only of the snapshot.

    `fy` and `fp` there describe the filing, not the number, so they are left out on purpose. The file
    doesn't say how a number was rounded or printed: `decimals` is None and `scale` 0 for all of them.
    """
    data = json.loads(body, parse_float=Decimal)
    facts: dict[tuple, Fact] = {}
    for taxonomy, tags in data["facts"].items():
        for tag, detail in tags.items():
            for unit, rows in detail["units"].items():
                for row in rows:
                    key = (taxonomy, tag, unit, row.get("start"), row["end"], row["accn"])
                    if key in facts:
                        continue
                    facts[key] = Fact(
                        concept=f"{taxonomy}:{tag}",
                        value=Decimal(row["val"]),
                        unit=unit,
                        start=row.get("start"),
                        end=row["end"],
                        accession=row["accn"],
                        filed=row["filed"],
                        source="companyfacts",
                    )
    return list(facts.values())


# --- text ----------------------------------------------------------------------------------------


def _local(element: etree._Element) -> str:
    return etree.QName(element).localname.lower() if isinstance(element.tag, str) else ""


def _hidden(node: etree._Element) -> bool:
    return not _local(node) or _local(node) in SKIPPED or node.tag == f"{IX}header"


def _cell_text(cell: etree._Element) -> str:
    """The text of a table cell on one line."""
    parts: list[str] = []

    def walk(node: etree._Element) -> None:
        if _hidden(node):
            return
        gap = " " if _local(node) in BLOCKS or _local(node) == "br" else ""
        parts.append(gap + (node.text or ""))
        for child in node:
            walk(child)
            parts.append(child.tail or "")
        parts.append(gap)

    walk(cell)
    return " ".join("".join(parts).split())


def _row_text(row: etree._Element) -> str:
    """One table row: cells divided by " | ", with "$", "(" and "%" kept at their number."""
    line = ""
    for cell in row:
        text = _cell_text(cell) if _local(cell) in ("td", "th") else ""
        if not text:
            continue
        joined = not line or text[0] in ")%" or re.search(r"(^|[| ])[$€£(]+$", line)
        line += text if joined else " | " + text
    return line


def plain_text(root: etree._Element) -> str:
    """The visible text, one paragraph or table row per line. All offsets refer to this string."""
    lines: list[str] = []
    current: list[str] = []

    def flush() -> None:
        line = " ".join("".join(current).split())
        current.clear()
        if line:
            lines.append(line)

    def walk(node: etree._Element) -> None:
        if _hidden(node):
            return
        name = _local(node)
        block = name in BLOCKS or name == "br"
        if block:
            flush()
        if name == "tr" and not any(_local(d) == "table" for d in node.iterdescendants()):
            current.append(_row_text(node))
        else:
            current.append(node.text or "")
            for child in node:
                walk(child)
                current.append(child.tail or "")
        if block:
            flush()

    walk(root)
    flush()
    return "\n".join(lines) + "\n"


HEADINGS = re.compile(
    r"(?:PART I{1,3}V?,? ?)?(?:ITEM\s+\d{1,2}[ABC]?\b.*|NOTES?\s+(?:\d{1,2}|[A-Z])\b.*"
    r"|MANAGEMENT.S DISCUSSION AND ANALYSIS.*|RISK FACTORS|REPORTS? OF INDEPENDENT REGISTERED.*"
    r"|(?:CONSOLIDATED )?(?:STATEMENTS? OF|BALANCE SHEETS?|INCOME STATEMENTS?|CASH FLOWS? STATEMENTS?).*"
    r"|NON-GAAP FINANCIAL MEASURES.*|SEGMENT (?:RESULTS|OPERATIONS|INFORMATION).*)",
    re.IGNORECASE,
)
SHORTEST_SECTION = 400  # below that it is a line of a table of contents or a page header


def _heading(line: str) -> str | None:
    heading = " ".join(line.replace("|", " ").split())
    if run_in := re.match(r"NOTE \d{1,2}\. [A-Z][A-Z ,&’()-]{4,100}(?=\. )", heading):
        return run_in.group()  # the note's text goes on in the same line
    if len(heading) > 140 or not HEADINGS.fullmatch(heading):
        return None
    if re.search(r"\s\d{1,3}(?:[-–, ]+\d{1,3})*$", heading):
        return None  # a page number: this is the table of contents
    if re.fullmatch(r"(?i)item \d+[abc]?", heading):
        return None  # a page header
    if heading.endswith((".", ",", ";")) and len(heading) > 60:
        return None  # a sentence
    return heading


def find_sections(text: str) -> list[Section]:
    """Divides the whole text at its headings, without a gap. The part before the first is "Cover"."""
    marks: list[tuple[str, int]] = [("Cover", 0)]
    offset = 0
    for line in text.splitlines(keepends=True):
        if heading := _heading(line):
            marks.append((heading, offset))
        offset += len(line)
    sections: list[Section] = []
    ends = [start for _, start in marks[1:]] + [len(text)]
    for (name, start), end in zip(marks, ends, strict=True):
        if sections and (end - start < SHORTEST_SECTION or name.lower() == sections[-1].name.lower()):
            sections[-1] = sections[-1]._replace(end=end)
        else:
            sections.append(Section(name, start, end))
    return sections


# --- snapshot ------------------------------------------------------------------------------------


class Snapshot:
    """The filings on disk, in one folder or several. Each file is checked against the manifest's hash when it is opened."""

    def __init__(self, root: Path = Path("data/snapshot"), *more: Path):
        self.root = Path(root)
        self.more = [Snapshot(folder) for folder in more]
        self._documents: dict[str, tuple[str, list[Section], list[Fact]]] = {}
        self._facts: dict[int, list[Fact]] = {}

    @cached_property
    def manifest(self) -> dict:
        return json.loads(self._inside("manifest.json").read_text())

    @cached_property
    def filings(self) -> list[Filing]:
        own = [Filing.model_validate(row) for row in self.manifest["filings"]]
        known = {(filing.cik, filing.period_end) for filing in own}
        for one in (one for folder in self.more for one in folder.filings):
            if (one.cik, one.period_end) not in known:  # the same report twice would only confuse
                known.add((one.cik, one.period_end))
                own.append(one)
        return own

    def _home(self, accession: str) -> Snapshot:
        """The folder that holds a filing."""
        own = any(row["accession"] == accession for row in self.manifest["filings"])
        return (
            self
            if own
            else next((f for f in self.more if any(o.accession == accession for o in f.filings)), self)
        )

    def filing(self, accession: str) -> Filing:
        for filing in self.filings:
            if filing.accession == accession:
                return filing
        raise KeyError(accession)

    def _inside(self, file: str) -> Path:
        """The real path of a file, with links followed. The manifest may only name files of the snapshot."""
        path = (self.root / file).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError(f"{file} lies outside the snapshot folder")
        return path

    def read(self, file: str, sha256: str) -> bytes:
        body = gzip.decompress(self._inside(file).read_bytes())
        if hashlib.sha256(body).hexdigest() != sha256:
            raise ValueError(f"{file} isn't the file that the manifest describes")
        return body

    def _document(self, accession: str) -> tuple[str, list[Section], list[Fact]]:
        if accession not in self._documents:
            filing = self.filing(accession)
            root = parse_document(self._home(accession).read(filing.file, filing.sha256))
            text = plain_text(root)
            facts = inline_facts(root, accession, filing.filed)
            self._documents[accession] = (text, find_sections(text), facts)
        return self._documents[accession]

    def text(self, accession: str) -> str:
        return self._document(accession)[0]

    def sections(self, accession: str) -> list[Section]:
        return list(self._document(accession)[1])

    def facts(self, cik: int) -> list[Fact]:
        """Inline facts of the snapshot's filings, then the company's companyfacts."""
        if cik not in self._facts:
            filings = [f for f in self.filings if f.cik == cik]
            if not filings:
                raise KeyError(cik)
            facts = [fact for f in filings for fact in self._document(f.accession)[2]]
            for row in self.manifest["companyfacts"]:
                if row["cik"] == cik:
                    facts += company_facts(self.read(row["file"], row["sha256"]))
            self._facts[cik] = facts
        return list(self._facts[cik])
