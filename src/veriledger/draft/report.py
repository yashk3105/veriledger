"""Writes what was found: one page that opens from disk, a .csv and a .json with everything.

All text of the draft, the filing and the model is escaped here. The page runs only its own script, bound by
its hash, and asks for nothing from the network.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json
import re
from collections import Counter
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .check import LOOKS_RIGHT, LOOKS_WRONG, PERSON, RIGHT, UNCHECKED, WRONG, Item, Result
from .table import NUMBER, Table, fits

HERE = Path(__file__).resolve().parent
HEAD = [
    "No.", "Place", "Figure in the draft", "Result", "What the filing gives", "Reason", "Look at", "The model says", "Rows used",
    "Sum", "Line in the filing", "Section", "Filing", "Address", "Sentence in the draft",
    "Decision", "Name", "Date", "Note",
]  # fmt: skip
DECISIONS = {
    WRONG: ["Corrected", "Kept, see note", "Taken out"],
    LOOKS_WRONG: ["Corrected", "Kept, see note", "Taken out"],
    PERSON: ["Checked, it is right", "Corrected", "Taken out"],
    LOOKS_RIGHT: ["Read, it is right", "Corrected", "Taken out"],
    UNCHECKED: ["Checked, it is right", "Corrected", "Taken out"],
}
WIDE = 5  # columns that fit beside each other, also on paper
CLASSES = {WRONG: "wrong", LOOKS_WRONG: "read", PERSON: "person", LOOKS_RIGHT: "read", RIGHT: "right"}
CLASSES[UNCHECKED] = "open"
PATHS = {
    "read": '<path d="M8 4C6.500 2.800 4.500 2.500 2 2.500v10c2.500 0 4.500.3 6 1.500 1.500-1.200 3.500-1.500 6-1.500v-10c-2.500 0-4.500.3-6 1.500zM8 4v10"/>',
    "wrong": '<path d="M3 3l10 10M13 3L3 13"/>',
    "person": '<path d="M5 5.5a3 3 0 1 1 4.4 2.6C8.300 8.700 8 9.200 8 10.300M8 13v.4"/>',
    "right": '<path d="M2.500 8.500l3.700 3.800 7.300-8.600"/>',
    "open": '<path d="M3 8h10"/>',
}


def headline(result: Result) -> tuple[str, str]:
    """The answer, and what to do now."""
    counts, found = result.counts, len(result.items)
    wrong, person, right, unchecked = (counts[status] for status in (WRONG, PERSON, RIGHT, UNCHECKED))
    looks_wrong, looks_right = counts[LOOKS_WRONG], counts[LOOKS_RIGHT]
    if not found:
        return "There is no figure to check in this draft.", (
            "No amount, percentage or count was found in the text. Pictures aren't read."
        )
    figures = f"{found} figure{'s' if found > 1 else ''}"
    waits = []
    if looks_wrong and wrong:
        waits.append(f"{looks_wrong} look{'s' if looks_wrong == 1 else ''} wrong")
    if person:
        waits.append(f"{person} need{'s' if person == 1 else ''} a person")
    if looks_right:
        waits.append(f"{looks_right} look{'s' if looks_right == 1 else ''} right but must be read")
    if unchecked:
        waits.append(f"{unchecked} {'was' if unchecked == 1 else 'were'}n't checked")
    if wrong:
        first = f"Don't send it yet: {wrong} of {figures} {'is' if wrong == 1 else 'are'} wrong"
        rest = "Correct the wrong ones first. Each one is shown with the right figure and the line of the filing."
        return ", ".join([first, *waits]) + ".", rest
    if looks_wrong:
        first = f"Don't send it yet: {looks_wrong} of {figures} look{'s' if looks_wrong == 1 else ''} wrong"
        return ", ".join([first, *waits]) + ".", (
            "Read their proof first. Each one is shown with the line of the filing and the question to settle."
        )
    if waits:
        start = "Not ready yet: " if right else "Nothing is settled yet: "
        clear = f"no figure was found wrong, but of {figures} " if right else f"of {figures} "
        rest = "Settle these before it goes out. The others agree with the filings."
        return f"{start}{clear}{' and '.join(waits)}.", rest if right else "Settle these before it goes out."
    if found == 1:
        return "The one figure in this draft agrees with the filing.", MEANS
    return f"All {figures} agree with the filings.", MEANS


PURPOSE = (
    "For whoever signs this paper: which figures differ from the company's own annual report and which ones you "
    "still have to read, each with its proof, so that no wrong figure goes out under your name."
)
MEANS = (
    "Each figure follows from the filing named beside it, within the rounding of the draft. That says nothing "
    "about the words around the figures, or about what the draft leaves out."
)


# ---------------------------------------------------------------- .csv and .json


def harmless(text: str) -> str:
    """A spreadsheet runs a cell that starts with =, +, - or @. An apostrophe makes it plain text."""
    starts = re.match(r"\s*[=+\-@\t\r＝＋－＠]", text)
    return f"'{text}" if starts and not re.fullmatch(r"-?\d+(\.\d+)?", text) else text


def rows(result: Result) -> list[list[str]]:
    table = []
    for item in result.items:
        table.append(
            [
                str(item.figure.id), item.figure.place, item.figure.printed.strip(), item.status,
                item.correction or "", item.reason, item.look_at or "", item.model_words or "",
                " // ".join(f"{use.row}, {use.when}" for use in item.used), item.working or "",
                " // ".join(_plain_quote(source) for source in item.sources),
                " // ".join(source["section"] for source in item.sources),
                " // ".join(source["filing"] for source in item.sources),
                " ".join(dict.fromkeys(source["url"] for source in item.sources if source["url"])), item.sentence.strip(),
                "", "", "", "",
            ]
        )  # fmt: skip
    for other in result.others:
        reason = f"Not taken for a figure: {other.reason}"
        table.append(["", other.place, other.printed, "no figure", "", reason, *[""] * (len(HEAD) - 6)])
    return [[harmless(" ".join(cell.split())) for cell in row] for row in table]


def _plain_quote(source: dict[str, Any]) -> str:
    """The rows with their headings, or the sentence."""
    return " / ".join(part.as_text() for part in source["tables"]).replace("\n", " / ") or source["quote"]


def to_csv(result: Result) -> str:
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerows([HEAD, *rows(result)])
    return "\ufeff" + out.getvalue()  # Excel reads it as UTF-8 only with this mark


def to_json(result: Result, created: date) -> str:
    counts = result.counts
    body: dict[str, Any] = {
        "draft": {"name": result.draft.name, "sha256": result.draft.sha256, "notes": result.draft.notes},
        "created": str(created),
        "model": result.model,
        "model_calls": result.calls,
        "seal": result.seal,
        "answer": headline(result)[0],
        "counts": {"found": len(result.items), **counts},
        "filings": [filing.model_dump(mode="json", include={"company", "form", "accession", "period_end", "url", "sha256"})
                    for filing in result.filings],
        "figures": [_plain(item) for item in result.items],
        "no_figures": [vars(other) for other in result.others],
    }  # fmt: skip
    return json.dumps(body, indent=1, ensure_ascii=False, default=str) + "\n"


def _plain(item: Item) -> dict[str, Any]:
    figure = item.figure
    return {
        "id": figure.id,
        "place": figure.place,
        "printed": figure.printed.strip(),
        "value": None if figure.value is None else f"{figure.value:f}",
        "status": item.status,
        "correction": item.correction,
        "reason": item.reason or None,
        "look_at": item.look_at,
        "sentence": item.sentence.strip(),
        "model_says": item.model_words,
        "sum": item.working,
        "used": [asdict(use) for use in item.used],
        "sources": [
            source | {"tables": [asdict(part) for part in source["tables"]]} for source in item.sources
        ],
    }


# ---------------------------------------------------------------- the page


def _e(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _shape(status: str) -> str:
    name = CLASSES[status]
    return (
        f'<svg class="shape {name}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.4" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{PATHS[name]}</svg>'
    )


def to_html(result: Result, created: date, file: str = "check", sample: bool = False) -> str:
    counts = result.counts
    parts = [_answer(result)]
    if counts[WRONG]:
        items = "".join(_item(item) for item in result.of(WRONG))
        parts.append(
            _part(WRONG, f"Wrong: correct {'this' if counts[WRONG] == 1 else 'these'} first", "", items)
        )
    if counts[LOOKS_WRONG]:
        note = "The filing gives another figure, but only a reader can say whether it is the one the draft means. Answer the question, then correct."
        body = "".join(_item(item) for item in result.of(LOOKS_WRONG))
        parts.append(_part(LOOKS_WRONG, "Looks wrong: read the proof", note, body))
    if counts[PERSON]:
        note = "The filing was read, but it didn't settle these. Nobody should send them on the word of a program."
        parts.append(
            _part(PERSON, "A person must decide", note, "".join(_item(i) for i in result.of(PERSON)))
        )
    if counts[LOOKS_RIGHT]:
        note = "Nobody has settled these yet. The filing gives the same figure: answer the one question, look at the marked number, and decide."
        body = "".join(_item(item) for item in result.of(LOOKS_RIGHT))
        parts.append(_part(LOOKS_RIGHT, "Looks right: read the proof", note, body))
    if counts[UNCHECKED]:
        note = "Nothing is known about these figures. Look them up by hand, or make the draft clearer and run it again."
        items = "".join(_item(item) for item in result.of(UNCHECKED))
        parts.append(_part(UNCHECKED, "Not checked", note, items, "unchecked"))
    if counts[RIGHT]:
        parts.append(_part(RIGHT, "Right", "", _rights(result.of(RIGHT))))
    parts += [_limits(result), _release(result, created)]
    script = (HERE / "page.js").read_text(encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    table = {"file": file, "head": HEAD, "rows": rows(result)}
    fields = {
        "hash": f"sha256-{digest}",
        "title": _e(f"{result.draft.name}: {headline(result)[0]}"),
        "name": _e(result.draft.name),
        "when": _e(f"Compared with the filings on {created:%B} {created.day}, {created.year}"),
        "sample": '<div class="sample"><div class="wrap">Sample: an invented draft about real filings, with mistakes '
        "put in on purpose</div></div>" if sample else "",
        "body": "\n".join(parts),
        "rows": json.dumps(table, ensure_ascii=False).replace("<", "\\u003c"),
        "script": script,
    }  # fmt: skip
    page = (HERE / "page.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda match: fields[match[1]], page)  # one pass: text can't add fields


def _answer(result: Result) -> str:
    first, rest = headline(result)
    counts = result.counts
    names = {WRONG: "wrong", LOOKS_WRONG: "look wrong", PERSON: "need a person", LOOKS_RIGHT: "look right"}
    names |= {UNCHECKED: "not checked", RIGHT: "right"}
    names = {
        status: name for status, name in names.items() if counts[status] or not status.startswith("look")
    }
    one = {LOOKS_WRONG: LOOKS_WRONG, PERSON: PERSON, LOOKS_RIGHT: LOOKS_RIGHT}
    names = {status: one.get(status, name) if counts[status] == 1 else name for status, name in names.items()}
    cells = "".join(
        f"<div><dt>{_shape(status)}{names[status]}</dt><dd><i>{'=' if n == 0 else '+'}</i>{counts[status]}</dd></div>"
        for n, status in enumerate(names)
    )
    buttons = (
        '<div class="tools"><button type="button" id="to-print">Print</button>'
        '<button type="button" id="to-csv">Export .csv</button>'
        '<button type="button" class="main" id="to-page">Save with decisions</button></div>'
    )
    return (
        f'<div class="answer"><p class="purpose">{_e(PURPOSE)}</p><h1>{_e(first)}</h1><p class="lead">{_e(rest)}</p>'
        f'<dl class="sum{" many" if len(names) > 4 else ""}" style="--cells: {len(names) + 1}"><div><dt>figures found</dt><dd>{len(result.items)}</dd></div>{cells}{buttons}</dl></div>'
    )


def _part(status: str, title: str, note: str, body: str, more: str = "") -> str:
    said = f'<p class="note">{_e(note)}</p>' if note else ""
    return f'<section class="part {more}"><h2>{_shape(status)}{_e(title)}</h2>{said}{body}</section>'


def _said(item: Item) -> str:
    """The draft's own sentence, with the figure marked as an editor would mark it."""
    figure, (start, end) = item.figure, item.at
    long = " long" if end - start > 24 else ""
    shown = _e(item.sentence[start:end])
    if item.status == WRONG:
        marked = f'<del class="fig{long}">{shown}</del> <ins>{_e(item.correction)}</ins>'
    else:
        asked = "" if item.status == UNCHECKED else " asked"
        marked = f'<b class="fig{long}{asked}">{shown}</b>'
        if item.correction:
            marked += f' <span class="gives">filing: {_e(item.correction)}</span>'
    around = ""
    if item.labels:
        around = f'<span class="cell">{_e(item.labels)}</span>'
    before, after = _e(item.sentence[:start].lstrip()), _e(item.sentence[end:].rstrip())
    return f'<p class="said" id="figure-{figure.id}">{around}{before}{marked}{after}</p>'


def _item(item: Item) -> str:
    head = f"<h3><b>{item.figure.id} · {_e(item.figure.place)}</b></h3>"
    why = f'<p class="why">{_e(item.reason)}</p>' if item.reason else ""
    if item.look_at:
        ask, mark, rest = item.look_at.partition("?")
        why += f'<p class="look"><b>{_e(ask + mark)}</b>{_e(rest)}</p>'
    words = ""
    if item.model_words:
        words = f'<p class="words"><span class="quiet">The model adds:</span> {_e(item.model_words)}</p>'
    proof = _proof(item)
    return (
        f'<article class="item{"" if proof else " bare"}"><div>{head}{_said(item)}{why}{words}</div>'
        f"{proof}{_sign(item)}</article>"
    )


def _proof(item: Item) -> str:
    """First what the sum takes, readable at a glance; then the lines of the filing under their headings."""
    lines, last = "", ""
    parts: list[Table] = []
    spots = list(dict.fromkeys((use.report, use.section, use.url) for use in item.used if use.report))
    told = _origin(*spots[0]) if len(spots) == 1 else ""

    def flush() -> str:
        return "".join(_table(part) for part in parts)

    for source in item.sources:
        origin = _origin(source["filing"], source["section"], source["url"])
        if last and origin != last:
            lines += flush() + last
            parts = []
        if not source["tables"]:
            lines += flush() + _quote(source["quote"], item)
            parts = []
        for part in source["tables"]:
            before = parts[-1] if parts else None
            if before and (before.corner, before.heads) == (part.corner, part.heads):
                known = [(row.label, row.cells) for row in before.rows]
                rows = [row for row in part.rows if (row.label, row.cells) not in known]
                parts[-1] = Table([*before.rows, *rows], before.corner, before.heads, before.problem)
            else:
                parts.append(part)
        last = origin
    lines += flush() + (last if last != told or told in lines else "")
    if not lines and not item.used:
        return ""
    label = '<p class="label">In the filing, word for word</p>' if lines else ""
    return f'<div class="proof">{_uses(item, told)}{label}{lines}</div>'


def _uses(item: Item, told: str) -> str:
    """Value, row and year of every number, the report and section once, and the sum."""
    if not item.used:
        return ""
    body = ""
    for use in item.used:
        where = ""
        if use.report and not told:
            origin = _origin(use.report, use.section, use.url)
            where = f'<tr class="where"><td colspan="3">{origin}</td></tr>'
        body += f'<tr><td class="n">{_e(use.amount)}</td><td>{_e(use.row)}</td><td>{_e(use.when)}</td></tr>{where}'
    working = ""
    if len(item.used) > 1:  # a single amount is its own sum
        name = "Sum" if item.status == WRONG else "Sum, not confirmed"
        working = f'<p class="working"><b>{name}:</b> {_e(item.working)}</p>'
    head = "<th>Value used</th><th>Row</th><th>Year</th>"
    return f'<table class="uses"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{told}{working}'


def _table(part: Table) -> str:
    problem = f'<p class="unread">{_e(part.problem)}</p>' if part.problem else ""
    if max(len(row.cells) for row in part.rows) > WIDE:
        return (_turned(part) if part.heads else _wrapped(part)) + problem
    used = {column for row in part.rows for column in row.used}
    mark = ' class="used"'
    head = ""
    if part.heads:
        cells = "".join(
            f'<th scope="col"{mark if n in used else ""}>{_e(name)}</th>' for n, name in enumerate(part.heads)
        )
        head = f'<thead><tr><th scope="col">{_e(part.corner)}</th>{cells}</tr></thead>'
    body = ""
    for row in part.rows:
        cells = "".join(
            f"<td{mark if n in row.used else ''}>{_e(cell)}</td>" for n, cell in enumerate(row.cells)
        )
        body += f'<tr><th scope="row">{_e(row.label)}</th>{cells}</tr>'
    return f'<div class="quoted"><table>{head}<tbody>{body}</tbody></table></div>{problem}'


def _turned(part: Table) -> str:
    """A table with many columns, its headings down the side: on paper nothing may be cut off."""
    heads = "".join(f'<th scope="col">{_e(row.label)}</th>' for row in part.rows)
    body, mark = "", ' class="used"'
    for n, name in enumerate(part.heads):
        used = any(n in row.used for row in part.rows)
        cells = "".join(f"<td{mark if n in row.used else ''}>{_e(row.cells[n])}</td>" for row in part.rows)
        body += f'<tr><th scope="row"{mark if used else ""}>{_e(name)}</th>{cells}</tr>'
    return (
        f'<div class="quoted"><table><thead><tr><th scope="col">{_e(part.corner)}</th>{heads}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def _wrapped(part: Table) -> str:
    return "".join(f'<p class="line">{_e(" | ".join([row.label, *row.cells]))}</p>' for row in part.rows)


def _quote(quote: str, item: Item) -> str:
    """A sentence of the filing, with the numbers of the sum marked in whatever scale they are printed."""
    values = {Decimal(value) for source in item.sources for value in source["values"]}
    at, done = 0, []
    for match in NUMBER.finditer(quote):
        number = Decimal(match[0].replace(",", ""))
        if len(match[0]) > 1 and any(fits(number, value) for value in values):
            done += [_e(quote[at : match.start()]), f'<b class="num">{_e(match[0])}</b>']
            at = match.end()
    return f'<p class="line">{"".join(done)}{_e(quote[at:])}</p>'


def _origin(report: str, section: str, url: str) -> str:
    return f'<p class="from">{_link(report, url)}{f", {_e(section)}" if section else ""}</p>'


def _link(text: str, url: str) -> str:
    if not url.startswith("https://"):
        return _e(text)
    return f'<a href="{_e(url)}" rel="noopener noreferrer">{_e(text)}</a>'


def _sign(item: Item) -> str:
    """One row: the decision, and a note that opens when it is needed. Name and date stand once, at the end."""
    number = item.figure.id
    picks = "".join(
        f'<label class="pick"><input type="radio" name="d{number}" value="{_e(text)}">{_e(text)}</label>'
        for text in DECISIONS[item.status]
    )
    return (
        f'<fieldset class="sign" data-id="{number}"><legend>Decision on figure {number}</legend>{picks}'
        '<details class="note"><summary>Note</summary><input type="text" data-field="note" autocomplete="off" '
        f'aria-label="Note on figure {number}"></details></fieldset>'
    )


def _rights(items: list[Item]) -> str:
    body = ""
    for item in items:
        rows = " and ".join(dict.fromkeys(f"“{use.row}”, {use.when}" for use in item.used))
        source = f"{rows}, {item.sources[0]['filing']}" if item.sources else rows
        body += (
            f'<tr><td class="n">{_e(item.figure.printed.strip())}</td><td class="n given">{_e(item.correction)}</td>'
            f"<td>{_e(item.labels or item.sentence.strip())}<small>{_e(item.figure.place)}</small></td>"
            f'<td><span class="in">{_e(item.working)}</span><small>{_e(source)}</small></td></tr>'
        )
    head = "<th>Draft</th><th>Filing</th><th>What it says</th><th>Where it comes from</th>"
    return f'<table class="rights"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _limits(result: Result) -> str:
    seen: dict[str, Counter] = {}
    for other in result.others:
        seen.setdefault(other.reason, Counter())[other.printed] += 1
    lines = []
    for reason, texts in seen.items():
        shown = ", ".join(f"{text} ({n} times)" if n > 1 else text for text, n in texts.most_common(12))
        more = f" and {len(texts) - 12} more in the .csv file" if len(texts) > 12 else ""
        lines.append(f"<li><b>{_e(reason[:1].upper() + reason[1:])}:</b> {_e(shown)}{more}</li>")
    others = (
        f"<h3>Numbers that were not taken for figures</h3><ul class='others'>{''.join(lines)}</ul>"
        if lines
        else ""
    )
    notes = "".join(f"<li>{_e(note)}.</li>" for note in result.draft.notes)
    return (
        '<section class="part last"><h2>What the answers mean</h2><div class="two"><div><h3>“Right” means</h3><ul>'
        "<li>The figure follows from the filing, by a sum that a program did again.</li>"
        "<li>The quoted line stands in the filing word for word.</li>"
        "<li>The difference is no more than the rounding of the draft.</li></ul>"
        "<h3>“Looks right” and “looks wrong” mean</h3><ul>"
        "<li>The sum holds, but only a reader can say whether it is the figure that the draft means.</li></ul></div>"
        "<div><h3>It doesn't mean</h3><ul>"
        "<li>That the words around a figure, its causes or an outlook are right.</li>"
        "<li>That nothing important is missing, or that the filing itself is free of errors.</li>"
        "<li>That the check can't err: a model chose the lines. Look at the proof before you rely on it.</li>"
        f'{notes}</ul></div></div><div style="margin-top:18px">{others}</div></section>'
    )


def _release(result: Result, created: date) -> str:
    cited = {source["accession"] for item in result.items for source in item.sources}
    used = [filing for filing in result.filings if filing.accession in cited]
    filings = "".join(
        f"<li>{_link(f'{f.company} {f.form}, year to {f.period_end}', f.url)} "
        f'<span class="quiet">{_e(f.accession)}</span></li>'
        for f in used
    )
    if len(used) < len(result.filings):
        filings += f"<li class='quiet'>{len(result.filings) - len(used)} other filings were there and weren't used.</li>"
    inputs = "".join(
        f'<label>{label}<input type="{kind}" data-field="{label.lower()}" autocomplete="off"></label>'
        for label, kind in (
            ("Name", "text"),
            ("Date", "date"),
            ("Version sent", "text"),
            ("Signature", "text"),
        )
    )
    seal = (
        f"<li>Proof record: folder “proof” beside this page. Its seal is <code>{result.seal}</code>. Anyone can confirm "
        "every sum again without AI: <code>python3 proof/check_record.py proof --seal (the seal)</code></li>"
        if result.seal
        else ""
    )
    waiting = len(result.items) - len(result.of(RIGHT))
    asked = (
        f"{result.calls} call{'s' * (result.calls != 1)} in this run"
        if result.calls
        else "answers of a saved run"
    )
    left = f"{waiting} of {waiting}" if waiting else "none"
    count = f'<b class="count">{left}</b>'
    bar = (
        f'<div class="bar"><div class="wrap"><span>Decisions still open: {count}</span>'
        '<button type="button" id="to-next">Next open figure</button></div></div>'
        if waiting
        else ""
    )
    return (
        '<section class="part last"><h2>Release</h2><p class="note">Name and date count for every decision above. '
        f'Decisions still open: {count}.</p><div class="release">{inputs}</div><ul class="basis"><li>Draft: {_e(result.draft.name)}, '
        f"fingerprint (SHA-256) <code>{result.draft.sha256}</code></li><li>Model: {_e(result.model)}, "
        f"{asked}</li>{seal}{filings}</ul></section>{bar}"
    )
