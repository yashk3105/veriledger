"""Reads a draft: .docx, .xlsx, .csv, .md and .txt, with the standard library and lxml.

A draft is an untrusted file. It is opened for reading only; nothing in it is run, no link is followed, and
sizes are limited while unpacking. Whatever isn't read (pictures, macros, comments) is said in `notes`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import etree

MAX_FILE = 20 * 2**20
MAX_PART = 40 * 2**20  # one unpacked part of a .docx or .xlsx
MAX_UNPACKED = 100 * 2**20
MAX_PARTS = 5000
MAX_CELLS = 100_000
MAX_TEXT = 3_000_000  # characters of the whole draft
MAX_LINE = 60_000  # characters of one paragraph or cell
KINDS = (".docx", ".xlsx", ".csv", ".md", ".txt")
HINTS = {
    ".docm": "it can hold macros; save it as .docx",
    ".xlsm": "it can hold macros; save it as .xlsx",
    ".doc": "save it as .docx",
    ".xls": "save it as .xlsx",
    ".pdf": "check the file that the PDF was made from",
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class DraftError(ValueError):
    """The draft can't be read, or isn't safe to read. The message is written for its author."""


@dataclass(frozen=True)
class Block:
    """One paragraph, line or cell, and the words around it that say what it is about."""

    place: str
    text: str
    around: dict[str, str] = field(default_factory=dict)  # "row", "column", "table", "heading", "before"
    cell: bool = False
    marks: tuple[tuple[int, int], ...] = ()  # raised digits: footnote numbers
    lines: tuple[tuple[int, int], ...] = ()  # (offset, line number), if the place depends on the offset
    problem: str | None = None  # why a figure in here can't be read

    def place_at(self, at: int) -> str:
        lines = [number for offset, number in self.lines if offset <= at]
        return f"Line {lines[-1]}" if lines else self.place


@dataclass(frozen=True)
class Draft:
    name: str
    sha256: str
    blocks: list[Block]
    notes: list[str]


def read(path: Path) -> Draft:
    path = Path(path)
    kind = path.suffix.lower()
    if kind not in KINDS:
        hint = HINTS.get(kind, f"it must be one of {', '.join(KINDS)}")
        raise DraftError(f"{path.name} can't be read: {hint}")
    if not path.is_file():
        raise DraftError(f"there is no file {path}")
    with path.open("rb") as file:
        body = file.read(MAX_FILE + 1)
    if len(body) > MAX_FILE:
        raise DraftError(f"{path.name} is larger than {MAX_FILE // 2**20} MB")
    notes: list[str] = []
    if kind == ".docx":
        blocks = _docx(_Package(body, path.name), notes)
    elif kind == ".xlsx":
        blocks = _xlsx(_Package(body, path.name), notes)
    elif kind == ".csv":
        blocks = _csv(_decode(body, path.name))
    else:
        blocks = _lines(_decode(body, path.name), kind == ".md")
    if sum(len(block.text) for block in blocks) > MAX_TEXT:
        raise DraftError(f"{path.name} holds more than {MAX_TEXT:,} characters")
    if any(len(block.text) > MAX_LINE for block in blocks):
        raise DraftError(f"{path.name} has a paragraph of more than {MAX_LINE:,} characters")
    return Draft(path.name, hashlib.sha256(body).hexdigest(), blocks, notes)


def _decode(body: bytes, name: str) -> str:
    if body.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "cp1252"]
    for encoding in encodings:
        try:
            text = body.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" not in text:
            return text.replace("\r\n", "\n").replace("\r", "\n")
        break
    raise DraftError(f"{name} isn't a text file")


# ---------------------------------------------------------------- tables, the same for every format


def _is_label(text: str) -> bool:
    """Words, or a year or date as it stands over a column; not an amount."""
    if re.fullmatch(r"\W*(?:19|20)\d\d\W*(?:\([^)]*\))?|3M\b.*", text):
        return True
    letters = len(re.findall(r"[^\W\d_]", re.sub(r"\b(?:million|billion|thousand|USD|bn|mn)\b", "", text)))
    return letters >= 2


def table_blocks(
    cells: dict[tuple[int, int], str], place, title: str, heading: str = "", extra: dict | None = None
) -> list[Block]:
    """Each cell with the labels of its row and the heads of its column. `cells` is keyed by row and column;
    `extra` gives more fields of a block for one cell."""
    extra = extra or {}
    rows: dict[int, list[int]] = {}
    for row, column in sorted(cells):
        rows.setdefault(row, []).append(column)
    titles, section, heads, last_head = [title] if title else [], "", {}, -9
    blocks, started = [], False
    for row, columns in rows.items():
        labels = [column for column in columns if _is_label(cells[row, column])]
        if len(labels) == len(columns):  # a row of words: a title, a section or the heads
            if len(columns) == 1 and started:
                section = cells[row, columns[0]][:200]
            elif len(columns) == 1:
                titles.append(cells[row, columns[0]][:200])
            else:
                old = heads if row - last_head == 1 else {}  # two rows of heads belong together
                heads = {column: cells[row, column][:120] for column in columns}
                heads |= {c: f"{old[c]} / {heads[c]}" if c in heads else old[c] for c in old}
                last_head = row
        else:
            started = True
        table = " / ".join([*titles[:4], *([section] if section else [])])
        for column in columns:
            left = [cells[row, c][:200] for c in labels if c < column][:5]
            around = {"heading": heading, "table": table, "row": " | ".join(left)}
            around["column"] = "" if row == last_head else heads.get(column, "")
            around = {name: words for name, words in around.items() if words and words != cells[row, column]}
            key = row, column
            blocks.append(Block(place(*key), cells[key], around, cell=True, **extra.get(key, {})))
    return blocks


def letters(column: int) -> str:
    """0 -> A, 27 -> AB."""
    name = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        name = chr(65 + rest) + name
    return name


# ---------------------------------------------------------------- text


def _csv(text: str) -> list[Block]:
    first = next((line for line in text.split("\n") if line.strip()), "")
    delimiter = max(",;\t|", key=first.count)
    cells: dict[tuple[int, int], str] = {}
    try:
        for row, values in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter)):
            for column, value in enumerate(values):
                if value.strip():
                    cells[row, column] = value.strip()
            if len(cells) > MAX_CELLS:
                raise DraftError(f"the table has more than {MAX_CELLS:,} cells")
    except csv.Error as error:
        raise DraftError(f"the .csv file can't be read: {error}") from None
    return table_blocks(cells, lambda row, column: f"Cell {letters(column)}{row + 1}", "")


def _clean(line: str) -> str:
    """Markdown without the signs that only set the type. Addresses of links are left out."""
    line = re.sub(r"!?\[([^\[\]]{0,500})\]\([^()\s]{0,2000}(?:\s\"[^\"]{0,300}\")?\)", r"\1", line)
    line = re.sub(r"\*\*|__|`", "", line)
    return re.sub(r"(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", "", line)


def _lines(text: str, markdown: bool) -> list[Block]:
    blocks: list[Block] = []
    heading = before = ""
    paragraph: list[tuple[int, str]] = []
    table: list[tuple[int, str]] = []

    def close() -> None:
        nonlocal before
        if paragraph:
            offset, lines = 0, []
            for number, line in paragraph:
                lines.append((offset, number))
                offset += len(line) + 1
            joined = "\n".join(line for _, line in paragraph)
            around = {"heading": heading, "before": before}
            around = {name: words for name, words in around.items() if words}
            blocks.append(Block(f"Line {paragraph[0][0]}", joined, around, lines=tuple(lines)))
            before = joined[-600:]
            paragraph.clear()
        if table:
            cells, numbers = {}, {}
            for row, (number, line) in enumerate(table):
                numbers[row] = number
                if re.fullmatch(r"[\s|:-]+", line):
                    continue
                for column, value in enumerate(line.strip().strip("|").split("|")):
                    if value.strip():
                        cells[row, column] = value.strip()
            if len(cells) > MAX_CELLS:
                raise DraftError(f"the table has more than {MAX_CELLS:,} cells")
            rows = dict(numbers)
            blocks.extend(
                table_blocks(
                    cells,
                    lambda row, column: f"Line {rows[row]}, column {column + 1}",
                    before[-200:],
                    heading,
                )
            )
            table.clear()

    for number, line in enumerate(text.split("\n"), 1):
        line = _clean(line.strip()) if markdown else line.strip()
        if markdown and line.startswith("|"):
            if paragraph:
                close()
            table.append((number, line))
            continue
        if table or not line:
            close()
        if not line:
            continue
        title = re.match(r"#{1,6}\s+(.*)", line) if markdown else None
        if title:
            close()
            around = {"heading": heading} if heading else {}
            blocks.append(Block(f"Line {number}", title[1], around))
            heading, before = title[1][:200], ""
            continue
        if re.match(r"(?:[-*+•]|\d{1,3}[.)])\s", line):  # an item of a list is a paragraph of its own
            close()
        paragraph.append((number, line))
    close()
    return blocks


# ---------------------------------------------------------------- the zip around .docx and .xlsx


class _Package:
    """Reads named parts of the zip in memory, with a limit on what comes out."""

    def __init__(self, body: bytes, name: str):
        self.name = name
        if body.startswith(b"\xd0\xcf\x11\xe0"):
            raise DraftError(f"{name} is locked with a password or in an old format; save an open copy")
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(body))
        except (zipfile.BadZipFile, ValueError, OSError):
            raise DraftError(f"{name} is damaged or isn't an Office file") from None
        infos = self.zip.infolist()
        if len(infos) > MAX_PARTS:
            raise DraftError(f"{name} has more than {MAX_PARTS:,} parts")
        self.names = {info.filename for info in infos}
        if len(self.names) != len(infos):
            raise DraftError(f"{name} holds two parts of the same name")
        self.left = MAX_UNPACKED

    def body(self, part: str) -> bytes:
        limit = min(MAX_PART, self.left)
        try:
            with self.zip.open(part) as file:  # counts what really comes out, not what the header says
                body = file.read(limit + 1)
        except KeyError:
            raise DraftError(f"{self.name} is damaged: {part} is missing") from None
        except (
            zipfile.BadZipFile,
            RuntimeError,
            NotImplementedError,
            EOFError,
            OSError,
            ValueError,
        ) as error:
            raise DraftError(f"{self.name} is damaged: {type(error).__name__}") from None
        except Exception as error:  # zlib.error has no common base with the others
            raise DraftError(f"{self.name} is damaged: {type(error).__name__}") from None
        if len(body) > limit:
            raise DraftError(f"{self.name} unpacks to more than the limit; it isn't opened")
        self.left -= len(body)
        return body

    def xml(self, part: str) -> etree._Element:
        body = self.body(part)
        parser = etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False,
            remove_comments=True, remove_pis=True,
        )  # fmt: skip
        try:
            root = etree.fromstring(body, parser)
        except (etree.XMLSyntaxError, ValueError):
            raise DraftError(f"{self.name} is damaged: {part} can't be read") from None
        if root.getroottree().docinfo.internalDTD is not None:  # Office never writes one
            raise DraftError(f"{self.name} defines entities; it isn't opened")
        return root

    def maybe(self, part: str) -> etree._Element | None:
        return self.xml(part) if part in self.names else None


def _some(notes: list[str], count: int, one: str, many: str) -> None:
    if count:
        notes.append(f"{count} {one if count == 1 else many}")


# ---------------------------------------------------------------- .docx


def _docx(package: _Package, notes: list[str]) -> list[Block]:
    root = package.xml("word/document.xml")
    blocks: list[Block] = []
    styles = _heading_styles(package.maybe("word/styles.xml"))
    body = root.find(f"{W}body")
    if body is None:
        raise DraftError(f"{package.name} is damaged: it has no text")
    _Word(styles, "").walk(body, blocks)
    for name in sorted(package.names):
        match = re.fullmatch(r"word/(header|footer|footnotes|endnotes)(\d*)\.xml", name)
        if not match:
            continue
        what = {
            "header": "Page header",
            "footer": "Page footer",
            "footnotes": "Footnote",
            "endnotes": "Endnote",
        }
        part = package.xml(name)
        if match[1] in ("header", "footer"):
            _Word(styles, what[match[1]]).walk(part, blocks)
            continue
        for note in part:
            if note.get(f"{W}type") in (None, "normal"):
                _Word(styles, f"{what[match[1]]} {note.get(f'{W}id')}").walk(note, blocks)
    media = [name for name in package.names if name.startswith("word/media/")]
    _some(notes, len(media), "picture isn't read; check figures in it by hand",
          "pictures aren't read; check figures in them by hand")  # fmt: skip
    charts = [
        name for name in package.names if re.match(r"word/(charts/chart|diagrams/data)[^/]*\.xml$", name)
    ]
    _some(notes, len(charts), "chart isn't read; check its figures by hand",
          "charts aren't read; check their figures by hand")  # fmt: skip
    embedded = [name for name in package.names if name.startswith("word/embeddings/")]
    _some(notes, len(embedded), "embedded file isn't opened", "embedded files aren't opened")
    if root.find(f".//{W}del") is not None or root.find(f".//{W}ins") is not None:
        notes.append("The draft has tracked changes: it was read as if all of them were accepted")
    if "word/comments.xml" in package.names:
        notes.append("Comments in the margin aren't read")
    _macros(package, notes)
    return blocks


def _macros(package: _Package, notes: list[str]) -> None:
    if any(name.lower().endswith("vbaproject.bin") for name in package.names):
        notes.append("The file holds macros; they weren't opened or run")


def _heading_styles(root: etree._Element | None) -> set[str]:
    found = set()
    for style in root.iter(f"{W}style") if root is not None else ():
        name = style.find(f"{W}name")
        if name is not None and re.match(r"(heading \d|title)", name.get(f"{W}val", ""), re.I):
            found.add(style.get(f"{W}styleId"))
    return found


class _Word:
    """Walks through the text of one part. Paragraphs and tables are counted as a reader would."""

    def __init__(self, styles: set[str], where: str):
        self.styles, self.where = styles, where
        self.paragraphs = self.tables = 0
        self.heading = self.before = ""

    def walk(self, node: etree._Element, blocks: list[Block]) -> None:
        waiting = [iter(node)]  # no recursion: the nesting depth is the file's choice
        while waiting:
            child = next(waiting[-1], None)
            if child is None:
                waiting.pop()
            elif child.tag == f"{W}p":
                self._paragraph(child, blocks)
            elif child.tag == f"{W}tbl":
                self._table(child, blocks)
            elif child.tag != f"{MC}Fallback":
                waiting.append(iter(child))

    def _paragraph(self, node: etree._Element, blocks: list[Block]) -> None:
        text, marks = _text_of(node)
        if text.strip():
            self.paragraphs += 1
            style = node.find(f"{W}pPr/{W}pStyle")
            is_heading = style is not None and style.get(f"{W}val") in self.styles
            place = self.where or (
                f"Heading “{text.strip()[:60]}”" if is_heading else f"Paragraph {self.paragraphs}"
            )
            around = {"heading": self.heading, "before": self.before}
            around = {name: words for name, words in around.items() if words}
            blocks.append(Block(place, text, around, marks=marks))
            if is_heading:
                self.heading, self.before = text.strip()[:200], ""
            else:
                self.before = text.strip()[-600:]
        for box in node.iter(f"{W}txbxContent"):  # text boxes stand inside a paragraph
            if not any(up.tag == f"{MC}Fallback" for up in box.iterancestors()) and _own_box(box, node):
                inner = _Word(self.styles, "Text box")
                inner.heading = self.heading
                inner.walk(box, blocks)

    def _table(self, node: etree._Element, blocks: list[Block]) -> None:
        self.tables += 1
        number, cells, extra = self.tables, {}, {}
        inner: list[etree._Element] = []
        rows = [row for row in node.iter(f"{W}tr") if next(row.iterancestors(f"{W}tbl")) is node]
        for r, row in enumerate(rows):
            column = 0
            for cell in row.iter(f"{W}tc"):
                if next(cell.iterancestors(f"{W}tr")) is not row:
                    continue
                text, marks = "", []
                for paragraph in cell.iter(f"{W}p"):
                    if next(paragraph.iterancestors(f"{W}tc")) is not cell:
                        continue
                    more, raised = _text_of(paragraph)
                    text += "\n" if text and more else ""
                    marks += [(start + len(text), end + len(text)) for start, end in raised]
                    text += more
                inner += [t for t in cell.iter(f"{W}tbl") if next(t.iterancestors(f"{W}tc")) is cell]
                span = cell.find(f"{W}tcPr/{W}gridSpan")
                if text.strip():
                    cells[r, column] = text
                    if marks:
                        extra[r, column] = {"marks": tuple(marks)}
                column += _whole(span.get(f"{W}val") if span is not None else "1")
            if len(cells) > MAX_CELLS:
                raise DraftError(f"a table has more than {MAX_CELLS:,} cells")
        where = f"{self.where}, table {number}" if self.where else f"Table {number}"
        blocks.extend(
            table_blocks(
                cells,
                lambda row, column: f"{where}, row {row + 1}, column {column + 1}",
                self.before[-200:],
                self.heading,
                extra,
            )
        )
        for table in inner:
            self._table(table, blocks)


def _whole(text: str | None) -> int:
    return min(int(text), 1000) if text and re.fullmatch(r"\d{1,4}", text) else 1


def _own_box(box: etree._Element, node: etree._Element) -> bool:
    """Not a box inside another box of the same paragraph: that one is reached by itself."""
    for up in box.iterancestors():
        if up is node:
            return True
        if up.tag == f"{W}txbxContent":
            return False
    return False


def _text_of(paragraph: etree._Element) -> tuple[str, tuple[tuple[int, int], ...]]:
    """The visible text, tracked deletions left out, and where raised digits stand in it."""
    parts, marks, length = [], [], 0
    for node in paragraph.iter(f"{W}t", f"{W}tab", f"{W}br", f"{W}noBreakHyphen"):
        ups = []
        for up in node.iterancestors():
            if up is paragraph:
                break
            ups.append(up)
        tags = {up.tag for up in ups}
        if tags & {f"{MC}Fallback", f"{W}txbxContent", f"{W}del", f"{W}pPr", f"{W}moveFrom"}:
            continue
        if node.tag == f"{W}t":
            piece = node.text or ""
            run = next((up for up in ups if up.tag == f"{W}r"), None)
            raised = run.find(f"{W}rPr/{W}vertAlign") if run is not None else None
            if raised is not None and raised.get(f"{W}val") == "superscript":
                piece = "\u2009" + piece  # a thin space, or "$5 million" and its footnote 4 are one word
                marks.append((length + 1, length + len(piece)))
        else:
            piece = "-" if node.tag == f"{W}noBreakHyphen" else " "
        parts.append(piece)
        length += len(piece)
    return "".join(parts), tuple(marks)


# ---------------------------------------------------------------- .xlsx

BUILT_IN = {
    1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 37: "#,##0;(#,##0)",
    38: "#,##0;(#,##0)", 39: "#,##0.00;(#,##0.00)", 40: "#,##0.00;(#,##0.00)", 41: "#,##0;(#,##0)",
    42: "$#,##0;($#,##0)", 43: "#,##0.00;(#,##0.00)", 44: "$#,##0.00;($#,##0.00)",
} | dict.fromkeys([*range(14, 23), *range(45, 48)], "yyyy-mm-dd")  # fmt: skip


def _xlsx(package: _Package, notes: list[str]) -> list[Block]:
    book = package.xml("xl/workbook.xml")
    links = package.maybe("xl/_rels/workbook.xml.rels")
    targets = {}
    for link in links.iter(f"{RELS}Relationship") if links is not None else ():
        if link.get("TargetMode") != "External":
            target = link.get("Target", "")
            targets[link.get("Id")] = posixpath.normpath(posixpath.join("/xl", target)).lstrip("/")
    strings = _strings(package.maybe("xl/sharedStrings.xml"))
    formats = _formats(package.maybe("xl/styles.xml"))
    props = book.find(f"{S}workbookPr")
    epoch = date(1904, 1, 1) if props is not None and props.get("date1904") in ("1", "true") else None
    blocks: list[Block] = []
    count = 0
    for sheet in book.iter(f"{S}sheet"):
        part = targets.get(sheet.get(f"{R}id"))
        if part is None or not part.startswith("xl/worksheets/"):
            continue  # charts on a sheet of their own are counted below
        name = sheet.get("name", "?")[:60]
        if sheet.get("state") in ("hidden", "veryHidden"):
            notes.append(f"The sheet “{name}” is hidden; its figures are checked too")
        cells, extra = _sheet(package.xml(part), strings, formats, epoch)
        count += len(cells)
        if count > MAX_CELLS:
            raise DraftError(f"the workbook has more than {MAX_CELLS:,} filled cells")
        blocks += table_blocks(
            cells, lambda row, column, name=name: f"Sheet “{name}”, cell {letters(column)}{row + 1}", name,
            extra=extra,
        )  # fmt: skip
    charts = [name for name in package.names if re.match(r"xl/(charts/chart|media/)", name)]
    _some(notes, len(charts), "chart or picture isn't read; check its figures by hand",
          "charts and pictures aren't read; check their figures by hand")  # fmt: skip
    if any(name.startswith("xl/externalLinks/") for name in package.names):
        notes.append(
            "The workbook links to other files. They weren't opened; the values saved here were read"
        )
    if any(re.match(r"xl/(comments|threadedComments)", name) for name in package.names):
        notes.append("Comments on cells aren't read")
    _macros(package, notes)
    return blocks


def _strings(root: etree._Element | None) -> list[str]:
    if root is None:
        return []
    return [_plain_string(item) for item in root.iter(f"{S}si")]


def _plain_string(item: etree._Element) -> str:
    texts = [t for t in item.iter(f"{S}t") if not any(up.tag == f"{S}rPh" for up in t.iterancestors())]
    return "".join(t.text or "" for t in texts)[:MAX_LINE]


def _formats(root: etree._Element | None) -> list[str]:
    if root is None:
        return []
    own = {n.get("numFmtId"): n.get("formatCode", "") for n in root.iter(f"{S}numFmt")}
    formats = root.find(f"{S}cellXfs")
    found = []
    for cell in formats if formats is not None else ():
        number = cell.get("numFmtId", "0")
        found.append(own.get(number) or BUILT_IN.get(_whole(number), "") if number != "0" else "")
    return found


def _sheet(root, strings, formats, epoch) -> tuple[dict, dict]:
    cells: dict[tuple[int, int], str] = {}
    extra: dict[tuple[int, int], dict] = {}
    size = 0
    for cell in root.iter(f"{S}c"):
        match = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", cell.get("r", ""))
        if not match:
            raise DraftError("the workbook is damaged: a cell has no address")
        column = 0
        for letter in match[1]:
            column = column * 26 + ord(letter) - 64
        key = int(match[2]) - 1, column - 1
        kind, value = cell.get("t", "n"), cell.find(f"{S}v")
        text = (value.text or "").strip() if value is not None else ""
        if kind == "s":
            text = strings[int(text)] if text.isdecimal() and int(text) < len(strings) else ""
        elif kind == "inlineStr":
            text = _plain_string(cell)
        elif kind == "b":
            text = ""
        elif kind == "e":
            text, extra[key] = text or "error", {"problem": f"the cell shows the error {text[:20]}"}
        elif kind == "n":
            if text:
                style = _whole(cell.get("s")) if cell.get("s") not in (None, "0") else 0
                code = formats[style] if style < len(formats) else ""
                text = show_number(text, code, epoch)
            elif cell.find(f"{S}f") is not None:
                text = "formula"
                extra[key] = {"problem": "the formula has no saved result; open and save the file once"}
        if text.strip():
            cells[key] = text
            size += len(text)
        if len(cells) > MAX_CELLS or size > MAX_TEXT:
            raise DraftError("a sheet of the workbook is too large")
    return cells, extra


def show_number(raw: str, code: str, epoch: date | None = None) -> str:
    """The number as the sheet shows it: percent, decimals, brackets, scaled by commas at the end."""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return raw
    if not value.is_finite() or abs(value.adjusted()) > 40:
        return raw
    parts = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.', lambda m: _literal(m[0]), code).split(";")
    part = parts[1] if value < 0 and len(parts) > 1 else parts[0]
    if re.search(r"[ymdhs]", re.sub(r"\[[^\]]*\]", "", parts[0]), re.I) and "0" not in parts[0]:
        start = epoch or date(1899, 12, 30)
        return date.fromordinal(start.toordinal() + int(value)).isoformat() if 0 < value < 80_000 else raw
    if not re.search(r"[0#?]", part):
        shown = f"{round(value, 10).normalize():,f}"  # General: as typed
        return shown if abs(value) >= 10_000 else shown.replace(",", "")
    body = re.search(r"[0#?][0#?,.]*", part)[0]
    if "%" in part:
        value *= 100
    value = value.scaleb(-3 * (len(body) - len(body.rstrip(","))))
    decimals = len(re.sub(r"[^0#?]", "", body.partition(".")[2]))
    size = f"{abs(round(value, decimals)):{',' if ',' in body.rstrip(',') else ''}.{decimals}f}"
    currency = next((sign for sign in "$€£" if sign in part), "")
    shown = f"{currency}{size}{'%' if '%' in part else ''}{_suffix(code.split(';')[0])}"
    if value < 0:
        return f"({shown})" if "(" in part else f"-{shown}"
    return shown


def _literal(piece: str) -> str:
    """What quoted text, escapes and [$€-2] add to a number format: only the signs that matter here."""
    if piece.startswith("["):
        piece = piece[2:].partition("-")[0] if piece.startswith("[$") else ""
    return "".join(char for char in piece if char in "$€£%()")


def _suffix(code: str) -> str:
    """A scale written into the format itself, as in 0.0"bn"."""
    match = re.search(r'"\s?(k|m|mn|mm|bn|b|tn|x|thousand|million|billion|trillion)"\W*$', code, re.I)
    return f" {match[1]}" if match else ""
