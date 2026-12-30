"""Turns the proven answers into what a reader signs: one status, one reason and one proof for each figure.

Only an answer whose sum the program compared with the draft counts as right or wrong. If the lines were found but
the sum can't settle the question by itself, the figure "looks" right or wrong, and the reader gets one question.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..claude import ProviderError
from ..models import Citation, Filing
from ..parse import Snapshot
from . import prove, record, table
from .figures import Figure, NoFigure, find, sentence, write
from .read import Draft

RIGHT, WRONG, PERSON, UNCHECKED = "right", "wrong", "needs a person", "not checked"
# An answer that code could not confirm by itself: somebody has to read its proof first.
LOOKS_RIGHT, LOOKS_WRONG = "looks right", "looks wrong"
STATUSES = (WRONG, LOOKS_WRONG, PERSON, LOOKS_RIGHT, RIGHT, UNCHECKED)
HARMLESS = "a rough amount"  # the one mark that needs no reader: the words around the figure say so


@dataclass
class Used:
    """One number of the sum, and where a reader finds it."""

    amount: str
    row: str
    when: str
    report: str = ""
    section: str = ""
    url: str = ""


@dataclass
class Item:
    """One figure of the draft and what became of it."""

    figure: Figure
    sentence: str
    at: tuple[int, int]  # the figure inside the sentence
    labels: str = ""  # of a table cell: what stands beside and above it
    status: str = UNCHECKED
    reason: str = ""  # said by the program
    correction: str | None = None  # in the draft's own way of writing
    working: str | None = None  # the sum with its numbers
    used: list[Used] = field(default_factory=list)
    look_at: str | None = None  # the one question to the reader of a proof that isn't confirmed
    model_words: str | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)  # "tables" holds the rows with headings


@dataclass
class Result:
    draft: Draft
    model: str
    items: list[Item]
    others: list[NoFigure]
    filings: list[Filing]
    calls: int = 0
    seconds: float = 0
    failures: list[str] = field(default_factory=list)
    seal: str = ""

    def of(self, status: str) -> list[Item]:
        return [item for item in self.items if item.status == status]

    @property
    def counts(self) -> dict[str, int]:
        counts = {status: len(self.of(status)) for status in STATUSES}
        if sum(counts.values()) != len(self.items):
            raise RuntimeError("the counts don't add up")
        return counts


class Saved:
    """Keeps every reply of the model in a file, so that a stopped run goes on and a finished one can be shown again.

    A reply counts only for the same question about the same draft, filings and model."""

    def __init__(self, path: Path, bound: str, reader: prove.Reader | None):
        self.path, self.bound, self.reader = path, bound, reader
        self.lock, self.known = threading.Lock(), {}
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    one = json.loads(line)
                    self.known[one["key"]] = one["reply"]
                except (ValueError, KeyError, TypeError):
                    continue  # a line that a crash cut off is asked again

    @property
    def calls(self) -> int:
        return self.reader.calls if self.reader else 0

    @property
    def tokens(self) -> int:
        return self.reader.tokens if self.reader else 0

    def ask(self, prompt: str, root: Path) -> list[dict[str, Any]]:
        key = hashlib.sha256(f"{self.bound}\n{prompt}".encode()).hexdigest()
        if key in self.known:
            return self.known[key]
        if self.reader is None:
            raise ProviderError("this question isn't in the saved run")
        reply = self.reader.ask(prompt, root)
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"key": key, "reply": reply}, ensure_ascii=False) + "\n")
        return reply


def bound(draft: Draft, snapshot: Snapshot, model: str) -> str:
    return " ".join([draft.sha256, model, *(filing.sha256 for filing in snapshot.filings)])


def run(
    draft: Draft,
    snapshot: Snapshot,
    reader: Any,
    model: str,
    proof: Path | None = None,
    tell: Callable[[str], None] = lambda line: None,
) -> Result:
    outcome = prove.run(draft, snapshot, reader, tell)
    names = prove.files(snapshot)
    items, taken = [], set()
    none: list[NoFigure] = []
    for checked in outcome.items:
        answer = checked.answer
        taken.add((answer.figure.place, answer.figure.printed))
        if answer.verdict == prove.NONE:
            none.append(NoFigure(answer.figure.place, answer.figure.printed, "says nothing about a company"))
            continue
        items.append(judge(answer, draft, snapshot, names))
    others = [one for one in find(draft)[1] if (one.place, one.printed) not in taken] + none
    result = Result(
        draft, model, items, others, snapshot.filings, outcome.calls, outcome.seconds, outcome.failures
    )
    if proof:
        around = {item.figure.id: {"sentence": item.sentence, "labels": item.labels} for item in items}
        texts = {name: snapshot.text(filing.accession) for name, filing in names.items()}
        answers = [one.answer for one in outcome.items if one.answer.figure.id in around]
        result.seal = record.write(proof, draft, answers, around, texts)
    return result


def judge(answer: prove.Answer, draft: Draft, snapshot: Snapshot, names: dict[str, Filing]) -> Item:
    figure = answer.figure
    item = _item(figure, draft)
    item.model_words = answer.why or None
    if answer.verdict is None:
        item.reason = figure.problem or "The model gave no answer for this figure."
        return item
    if answer.verdict == prove.OPEN:
        item.status = PERSON
        item.reason = "The filings here don't settle it."
        return item
    right = answer.verdict == prove.RIGHT
    _show(item, answer, snapshot, names)
    marks = [mark for mark in answer.marks if not mark.startswith(HARMLESS)]
    if answer.level == "checked" and (not right or not marks):
        item.status = RIGHT if right else WRONG
    else:
        item.status = LOOKS_RIGHT if right else LOOKS_WRONG
    if answer.level == "failed":
        item.reason = "The proof doesn't hold, so this rests on the model's word alone."
        item.look_at = f"Does the filing say so? {_sentence(answer.faults[0])}"
        item.working = None
    elif item.status in (LOOKS_RIGHT, LOOKS_WRONG):
        item.look_at = _question((marks or ["read the lines"])[0])
    elif marks:
        item.reason = _sentence(marks[0])
    if answer.result is not None and re.search(r"\d", figure.printed):
        exact = abs(answer.result).scaleb(figure.power)
        finer = right and figure.kind in (
            "percent",
            "times",
            "points",
        )  # what the rounding of the draft hides
        item.correction = _as_printed(figure, exact, figure.decimals + finer)
    if not right and (item.status == LOOKS_WRONG or item.correction is None):
        item.correction = answer.correct or item.correction
    return item


def _as_printed(figure: Figure, value: Any, decimals: int) -> str:
    """Another amount, written the way the draft writes this one: a cell under "$ million" holds the bare number."""
    if prove.BASIS.search(figure.printed):
        return f"{_short(value * 100)} basis points"
    text = write(figure, value, decimals)
    if not re.search(r"[A-Za-z]", figure.printed):
        text = re.sub(r"\s[a-z ]+$", "", text)
    return text if "$" in figure.printed or figure.kind != "USD" else text.replace("$", "")


def _question(mark: str) -> str:
    """The one thing that a reader has to settle, in one question."""
    if "in words" in mark:
        return "Do the words of the draft fit this sum? A program can't compare words with a number."
    if "about its meaning" in mark or "about their meaning" in mark:
        return "Is the figure used the right way? The number matches; the doubt is about its direction or meaning."
    if mark.startswith("inside the draft"):
        return f"Which one is meant? The filing gives this figure, but {mark}."
    return f"Is this the figure that the draft means? {_sentence(mark)}"


def _show(item: Item, answer: prove.Answer, snapshot: Snapshot, names: dict[str, Filing]) -> None:
    """The numbers of the sum with their rows, and the quoted lines under their headings."""
    seen = set()
    shown = answer.calc or ""
    for one, spot in zip(answer.numbers, answer.spots, strict=False):
        filing = names[spot.file]
        text = snapshot.text(filing.accession)
        start, end = _place(text, spot.line, str(one["quote"]))
        section = next((s.name for s in snapshot.sections(filing.accession) if s.start <= start < s.end), "")
        section = " ".join(section.split())[:120]
        report = f"{filing.company} {filing.form} for the year to {filing.period_end}"
        amount = str(one["value"])
        bare = re.sub(r"^\((.*)\)$", r"-\1", amount.replace("$", "").strip())
        when = spot.column or (" or ".join(map(str, spot.years)) if spot.years else "see the line")
        item.used.append(Used(amount, spot.row or spot.heading, when, report, section, filing.url))
        shown = re.sub(rf"\b{re.escape(str(one['name']))}\b", bare.replace("\\", ""), shown)
        if (spot.file, spot.line) in seen:
            continue
        seen.add((spot.file, spot.line))
        size = abs(prove.amount(one["value"]))
        quote = text[start:end]
        citation = Citation(accession=filing.accession, quote=quote, start=start, end=end, verified=True)
        numbers = [
            table.Wanted(abs(prove.amount(n["value"])), set(s.years))
            for n, s in zip(answer.numbers, answer.spots, strict=False)
            if (s.file, s.line) == (spot.file, spot.line)
        ]
        item.sources.append(
            {
                "quote": " ".join(quote.split())[:800],
                "tables": table.tables(citation, snapshot, numbers),
                "values": [str(size)],
                "section": section,
                "filing": report,
                "accession": filing.accession,
                "url": filing.url,
            }
        )
    if answer.result is not None:
        yearly = f", per year over {answer.years} years" if answer.years else ""
        unit = " percentage points" if prove.BASIS.search(answer.figure.printed) else ""
        item.working = f"{shown}{yearly} = {_short(answer.result)}{unit}"


def _place(text: str, line: int, quote: str) -> tuple[int, int]:
    """Where a line of the filing starts and ends. Lines are counted without the empty ones."""
    at = 0
    for number, one in enumerate((one for one in text.split("\n") if one.strip()), 1):
        at = text.index(one, at)
        if number == line:
            return at, at + len(one)
        at += len(one)
    raise ValueError(f"the filing has no line {line}: {quote[:60]!r}")


def _short(value: Any) -> str:
    text = f"{round(value, 3):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _sentence(text: str) -> str:
    return f"{text[:1].upper()}{text[1:]}".rstrip(".") + "."


def _item(figure: Figure, draft: Draft) -> Item:
    block = draft.blocks[figure.block]
    text, around = block.text, block.around
    left, right = sentence(text, figure.start, figure.end)
    if right - left > 500:  # a wall of text: only the part around the figure
        left, right = max(left, figure.start - 200), min(right, figure.end + 200)
    labels = ", ".join(around[name] for name in ("row", "column") if name in around) if block.cell else ""
    return Item(figure, text[left:right], (figure.start - left, figure.end - left), labels)
