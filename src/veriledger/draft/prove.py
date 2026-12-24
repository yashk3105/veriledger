"""Read first, prove afterwards.

The model reads the whole draft with the filings beside it, twice and independently. Then code checks every answer:
does the quoted line stand in the filing word for word, does each number stand in its quote, and does the sum come out
at what the answer says about the printed figure? Where the two readings differ, or a proof fails, the model looks at
that figure once more and is told what was wrong. A proof that still fails is marked. It never removes an answer.
"""

from __future__ import annotations

import contextlib
import re
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .. import mathcheck
from ..claude import LimitReached, ProviderError, Reader
from ..models import Filing
from ..parse import Snapshot
from .figures import Figure, find
from .locate import Source, Spot, flat, same
from .read import Draft

AT_ONCE = 6
BATCH = 25  # figures in one request at most; the whole draft is always there to read
READINGS = 1  # in the test of 173 figures each reading alone had every verdict right
RIGHT, WRONG, OPEN, NONE = "right", "wrong", "can't tell", "no claim"
VERDICTS = (RIGHT, WRONG, OPEN, NONE)
_PART = r"(?:half|halves|thirds?|quarters?|fourths?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?)"
_COUNT = r"(?:an?|one|two|three|four|five|six|seven|eight|nine)"
_FRACTION = re.compile(rf"\b{_COUNT}[\s-]{_PART}\b|\b(?:doubled|tripled|halved|quadrupled)\b", re.I)
MAYBE = ("a length of time", "a small count in words")  # left out by `find`, but some of them say something
ROUGH = Decimal("0.05")  # "almost four-fifths" for 79.6%

SHAPE = """Answer with only a JSON array, nothing around it, one object per figure:
{"id": the number of the figure,
 "verdict": "right" | "wrong" | "can't tell" | "no claim",
 "numbers": [{"name": "a", "value": the number exactly as the filing prints it, "year": the fiscal year it belongs to, such as 2026, or null, "file": the file in "filings", "quote": the whole line of the filing that holds it with the name of its row, copied exactly}],
 "calc": a sum with only those names, numbers and + - * / ( ) abs(), which gives the figure as it should stand in the draft, in the draft's own unit, never rounded and never using the draft's own figure, so 78114 million for a figure in $bn is "a/1000" and a share in percent is "a/b*100"; no powers: for compound growth over n years give the total factor "a/b" and set "years" to n,
 "years": n for compound growth per year, else null,
 "rough": true if the draft only gives a rough amount, such as "almost four-fifths",
 "correct": the correct figure with its unit, or null if the draft is right or it can't be settled,
 "why": one sentence, and for "wrong" it says what went wrong}"""

TASK = """Please check the figures in draft.txt before we send it out. It is the text of {name}; each line starts with its place in square brackets, and every figure to check is marked like this: ⟦12: $13.7bn⟧. The folder "filings" holds the text of the companies' annual reports (Form 10-K), the only source you may use.

Read the whole draft first: what a figure means often depends on its heading, its row and column, a footnote or the sentence before. Then check {which}. For each one, find the source in the filings, compare, calculate where needed, and say one of:
- "right": the filings support it as the draft states it, at the precision it is written in
- "wrong": the filings contradict it
- "can't tell": these filings can't settle it, for example another company, a period they don't cover, or the authors' own estimate
- "no claim": it says nothing about a company, such as a page number or a count of the draft's own sections

If a figure about a company stands in the draft without a mark, also one in words such as "nearly doubled", add {{"id": null, "place": its place, "printed": its words exactly}}.

Look at what the words around the figure claim: the period, the company or segment, the unit and scale, the direction, basic or diluted, GAAP or adjusted, percent or percentage points, and what a total includes.

{shape}
For "can't tell" and "no claim", "numbers" is empty and "calc" is null."""

AGAIN = """Please look again at some figures in draft.txt. It is the text of {name}; each line starts with its place in square brackets, and the figures are marked like this: ⟦12: $13.7bn⟧. The folder "filings" holds the text of the companies' annual reports (Form 10-K), the only source you may use.

Earlier answers about these figures disagree or their proof has a fault. None of them has to be right. Go back to the draft and the filings, decide afresh, and give a proof without that fault:

{open}

"right": the filings support it as the draft states it, at the precision it is written in. "wrong": the filings contradict it. "can't tell": these filings can't settle it. "no claim": it says nothing about a company.

{shape}
For "can't tell" and "no claim", "numbers" is empty and "calc" is null."""


@dataclass
class Answer:
    figure: Figure
    verdict: str | None = None
    numbers: list[dict[str, Any]] = field(default_factory=list)
    calc: str | None = None
    years: int | None = None
    rough: bool = False
    correct: str | None = None
    why: str = ""
    result: Decimal | None = None  # the figure as the filing gives it, worked out here
    faults: list[str] = field(default_factory=list)  # the proof doesn't hold
    marks: list[str] = field(default_factory=list)  # the proof holds, and a reader should look at this
    spots: list[Spot] = field(default_factory=list)  # where each number stands
    correction: str | None = None  # the figure as it should stand, written by code

    meaning: bool = False  # the sum holds, but only a person can say whether it settles the claim

    @property
    def level(self) -> str:
        """checked: the program compared the sum with the claim. located: the lines are there, a person compares."""
        if self.verdict not in (RIGHT, WRONG):
            return ""
        return "failed" if self.faults else "located" if self.meaning else "checked"

    @property
    def proven(self) -> bool:
        return self.level == "checked"


@dataclass
class Checked:
    """What became of one figure: the answer, and how it was reached."""

    answer: Answer
    first: list[str | None]  # the verdict of each reading
    looked_again: bool = False
    disputed: bool = False  # the answers differed, and this one won
    cause: str = ""  # why it was looked at again
    earlier: list[Answer] = field(default_factory=list)


@dataclass
class Outcome:
    items: list[Checked]
    calls: int
    seconds: float
    tokens: int
    failures: list[str]


# ---------------------------------------------------------------- the folder that the model may read


def candidates(draft: Draft) -> list[Figure]:
    """Every figure that `find` reads, and the counts and lengths of time it passes over. The model sorts them."""
    figures, others = find(draft)
    taken = {(figure.block, figure.start) for figure in figures}
    for other in others:
        if other.reason not in MAYBE:
            continue
        for index, block in enumerate(draft.blocks):
            spots = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(other.printed)}(?!\w)", block.text)]
            spot = next(
                (at for at in spots if (index, at) not in taken and block.place_at(at) == other.place), None
            )
            if spot is not None:
                taken.add((index, spot))
                number = re.match(r"\d[\d,]*(?:\.\d+)?", other.printed)
                size = Decimal(number[0].replace(",", "").rstrip(".")) if number else None
                figures.append(Figure(0, index, spot, spot + len(other.printed), other.place, other.printed,
                                      value=size, decimals=-size.as_tuple().exponent if number else 0))  # fmt: skip
                break
    for index, block in enumerate(draft.blocks):  # "almost four-fifths", "nearly doubled"
        for match in _FRACTION.finditer(block.text):
            if not any(f.block == index and f.start < match.end() and match.start() < f.end for f in figures):
                figures.append(
                    Figure(0, index, match.start(), match.end(), block.place_at(match.start()), match[0])
                )
    figures.sort(key=lambda one: (one.block, one.start))
    return [replace(figure, id=number) for number, figure in enumerate(figures, 1)]


def folder(draft: Draft, figures: list[Figure], snapshot: Snapshot, root: Path) -> dict[str, str]:
    """Writes the draft with its figures marked, and the filings. Returns the text of each filing by file name."""
    marks: dict[int, list[Figure]] = {}
    for figure in figures:
        marks.setdefault(figure.block, []).append(figure)
    lines = []
    for index, block in enumerate(draft.blocks):
        text = block.text
        for figure in sorted(marks.get(index, []), key=lambda one: one.start, reverse=True):
            shown = text[figure.start : figure.end]
            text = f"{text[: figure.start]}⟦{figure.id}: {shown}⟧{text[figure.end :]}"
        lines.append(f"[{block.place}] {text}")
    (root / "draft.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "filings").mkdir()
    texts = {name: snapshot.text(filing.accession) for name, filing in files(snapshot).items()}
    for name, text in texts.items():
        (root / "filings" / name).write_text(text, encoding="utf-8")
    return texts


def files(snapshot: Snapshot) -> dict[str, Filing]:
    """The name under which the model reads each filing."""
    found: dict[str, Filing] = {}
    for filing in snapshot.filings:
        label = re.sub(r"[^\w&-]+", " ", f"{filing.company} {filing.form} {filing.period_end}").strip()
        found[f"{label}.txt" if f"{label}.txt" not in found else f"{label} {filing.accession}.txt"] = filing
    return found


# ---------------------------------------------------------------- the model


# ---------------------------------------------------------------- the proof


def amount(text: Any) -> Decimal | None:
    """12,345 | (12,345) | -3 | $4.87 | 39.3% . The sign of a bracket is kept."""
    # "$8.2 billion" stands for 8.2, as it is printed: the scale is read from the line itself.
    body = re.sub(
        r"(?<=\d)\s*(?:thousand|million|billion|trillion)s?$", "", flat(str(text)).strip(), flags=re.I
    )
    body = body.replace("$", "").replace("%", "").replace(" ", "").replace(",", "")
    minus = body.startswith("(") or body.startswith("-")
    try:
        value = Decimal(body.strip("()-+"))
    except InvalidOperation:
        return None
    return -value if minus else value


def shown(figure: Figure) -> Decimal | None:
    """The figure as printed, in its own unit: 13.7 for $13.7bn."""
    return None if figure.value is None else abs(figure.value) / Decimal(10) ** figure.power


_HEDGE = re.compile(
    r"\b(?:about|around|roughly|approximately|nearly|almost|close to|some|over|more than|just (?:over|under)|under|less than|or so|north of|up to)\b|~",
    re.I,
)  # noqa: E501
_GREW = re.compile(r"\b(?:grew|grow\w*|rose|rise\w*|increas\w+|up|gain\w*|climb\w*)\b", re.I)
_LITERALS = {"1", "2", "4", "12", "100", "1000", "1000000", "1000000000"}
_DAYS = {"52", "53", "360", "365", "366"}  # weeks and days of a year
_PARTS = dict(
    half=2, halves=2, third=3, quarter=4, fourth=4, fifth=5, sixth=6, seventh=7, eighth=8, ninth=9, tenth=10
)
_COUNTS = dict(a=1, an=1, one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9)


BASIS = re.compile(r"\bbasis[\s-]points?\b|bps?\b", re.I)
_ABOVE = re.compile(r"\b(?:more than|over|above|at least|just over|north of)\s*$", re.I)
_BELOW = re.compile(r"\b(?:nearly|almost|just under|under|less than|close to|not quite|up to)\s*$", re.I)
_ABOUT = Decimal("0.1")


def in_words(printed: str) -> tuple[Decimal, bool] | None:
    """What an amount in words stands for, and whether it is a multiple ("doubled") or a share ("a third")."""
    text = printed.lower()
    for word, times in (("doubled", 2), ("tripled", 3), ("quadrupled", 4)):
        if word in text:
            return Decimal(times), True
    if "halved" in text:
        return Decimal("0.5"), True
    found = re.search(r"\b(an?|one|two|three|four|five|six|seven|eight|nine)[\s-](\w+?)s?\b", text)
    part = found and _PARTS.get(found[2], _PARTS.get(found[2].removesuffix("e")))
    return (Decimal(_COUNTS[found[1]]) / part, False) if part else None


def words_fit(printed: str, result: Decimal, calc: str, around: str) -> bool | None:
    """Whether the sum gives what the words say. "more than doubled": from 2 up to 3. None: they can't be compared."""
    meant = in_words(printed)
    if meant is None:
        return None
    value, multiple = meant
    got = result / 100 if re.search(r"\*\s*100\b", calc) else result
    if multiple and re.search(r"-", calc):  # a growth rate: 100% more is twice as much
        got += 1
    before = f"{around}{printed[: re.search(r'doubled|tripled|quadrupled|halved', printed, re.I).start()] if multiple else ''}"
    if _ABOVE.search(before):
        return value <= got < (value + 1 if multiple and value >= 2 else value * Decimal("1.2"))
    if _BELOW.search(before):
        return value * (1 - _ABOUT) <= got < value
    return abs(got - value) <= value * _ABOUT


def bent(calc: str, printed: str) -> str | None:
    """A sum that was shaped to meet the draft: rounding, or a number that stands in no filing."""
    if "round" in calc:
        return "bent sum: it rounds, and rounding is not its job"
    own = {_plain(one) for one in re.findall(r"\d[\d,]*(?:\.\d+)?", printed)}
    for match in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?", calc):
        number, divides = match[0], calc[: match.start()].rstrip().endswith("/")
        terms = 1 + len(re.findall(r"\+", calc))
        if number in _LITERALS or number in _DAYS or (divides and number == str(terms)):
            continue
        what = "it uses the draft's own figure" if _plain(number) in own else f"{number} comes from no filing"
        return f"bent sum: {what}"
    return None


def _plain(number: str) -> str:
    return f"{Decimal(number.replace(',', '')).normalize():f}"


def prove(answer: Answer, sources: dict[str, Source], around: str = "") -> None:
    """Fills `result`, `faults`, `marks` and `spots`. Uses nothing of the model's judgement but its quotes and its sum.

    `around` holds the words right before the figure. Without them no rough amount is accepted."""
    answer.faults, answer.marks, answer.spots = [], [], []
    answer.result = answer.correction = None
    answer.meaning = False
    if answer.verdict not in VERDICTS:
        answer.faults.append("there is no answer for this figure")
        return
    if answer.verdict in (OPEN, NONE):
        return
    in_sum = set(re.findall(r"[A-Za-z_]\w*", answer.calc or "")) - {"abs", "round", "sum"}
    answer.numbers = [one for one in answer.numbers if one.get("name") in in_sum]  # named and not used
    values: dict[str, Decimal] = {}
    for one in answer.numbers:
        value, quote = one.get("value"), str(one.get("quote") or "")
        file, size = Path(str(one.get("file") or "")).name, amount(value)
        if size is None:
            answer.faults.append(f"{value!r} is not a number")
            continue
        values[one["name"]] = size
        source = sources.get(file)
        if source is None:
            answer.faults.append(f"there is no filing called {file!r}")
            continue
        spot = source.spot(size, quote)
        if spot is None:
            there = bool(source.hits(quote))
            what = f"the number {value} does not stand in its quote" if there else (
                f"this quote does not stand in {file} word for word: {quote[:160]!r}")  # fmt: skip
            answer.faults.append(what)
            continue
        answer.spots.append(spot)
        _look(one, spot, quote, answer)
    if not values or not answer.calc:
        answer.faults.append("there is no sum with numbers from the filings")
    if answer.faults:
        return
    result = _worked_out(answer, values)
    if result is None:
        return
    answer.result = result
    fault = bent(answer.calc, answer.figure.printed)
    if fault:
        answer.faults.append(fault)
        return
    _scale(answer, values)
    _compare(answer, sources, around)


def _look(one: dict[str, Any], spot: Spot, quote: str, answer: Answer) -> None:
    if not re.search(r"[A-Za-z]{2}", quote):
        answer.marks.append(
            f"the quote for {one.get('value')} is a bare number: it stands in the row {spot.row!r}"
        )
    said = re.search(r"(?:19|20)\d\d", str(one.get("year") or ""))
    if said and spot.years and int(said[0]) not in spot.years:
        years = " or ".join(map(str, spot.years))
        answer.marks.append(f"{one.get('value')} stands in the column of {years}, not of {said[0]}")


def _worked_out(answer: Answer, values: dict[str, Decimal]) -> Decimal | None:
    try:
        result = Decimal(
            str(mathcheck.verify(answer.calc, values, Decimal(0), Decimal(0), Decimal(0)).computed)
        )
    except (mathcheck.MathRefused, ValueError, ArithmeticError) as error:
        answer.faults.append(f"the sum could not be worked out: {error}")
        return None
    if answer.years:
        if result <= 0:
            answer.faults.append("a compound rate needs a positive factor")
            return None
        result = (result ** (Decimal(1) / Decimal(int(answer.years))) - 1) * 100
        years = [spot.years[0] for spot in answer.spots if len(spot.years) == 1]
        if len(years) == len(answer.spots) and max(years) - min(years) != answer.years:
            answer.marks.append(f"the years {min(years)} and {max(years)} are not {answer.years} years apart")
    return result


def _scale(answer: Answer, values: dict[str, Decimal]) -> None:
    """The filing says "in millions" and the draft "$bn": then the sum has to divide by a thousand, and by nothing else."""
    powers = {spot.power for spot in answer.spots}
    if answer.figure.kind in ("percent", "points", "times", "number") or answer.years or len(powers) != 1:
        return
    power, result = powers.pop(), answer.result
    bare = re.sub(r"(?<![\w.])1(?:000){1,3}(?![\w.])", "1", answer.calc)
    try:
        raw = Decimal(str(mathcheck.verify(bare, values, Decimal(0), Decimal(0), Decimal(0)).computed))
    except (mathcheck.MathRefused, ValueError, ArithmeticError):
        return
    if power is None or not raw or not result or "/" in re.sub(r"/\s*1(?![\w.])", "", bare):
        return
    if abs(result) < 1000 and answer.figure.power == 0 and result == raw:
        return  # an amount per share under "in millions, except per share amounts"
    if raw.scaleb(power - answer.figure.power) != result:
        answer.marks.append("the scale of the filing and the scale of the draft don't lead to this sum")


def _compare(answer: Answer, sources: dict[str, Source], around: str) -> None:
    figure, result = answer.figure, answer.result
    printed = shown(figure)
    if BASIS.search(figure.printed) and printed and abs(result) > printed * 10:
        # The draft's figure is kept in percentage points, and this sum gives basis points.
        answer.calc, answer.result = f"({answer.calc})/100", result / 100
        result = answer.result
    if not re.search(r"\d", figure.printed):
        fit = words_fit(figure.printed, result, answer.calc, around)
        if fit is None:
            answer.meaning = True
            answer.marks.append("the claim is in words, so only a person can compare it with the sum")
        elif fit is not (answer.verdict == RIGHT):
            if answer.verdict == RIGHT:
                answer.faults.append(
                    f"the answer is right, but the sum gives {result:.6g} for {figure.printed!r}"
                )
            else:
                answer.meaning = True
                answer.marks.append("the sum fits the words: the objection is about their meaning")
        return
    if printed is None:
        answer.meaning = True
        answer.marks.append("the claim is in words, so only a person can compare it with the sum")
        return
    step = Decimal(1).scaleb(-figure.decimals)
    fits = abs(abs(result) - printed) < step / 2 or abs(result).quantize(step, ROUND_HALF_UP) == printed
    near = printed != 0 and abs(abs(result) - printed) <= printed * ROUGH
    if _ABOVE.search(around):
        near = printed <= abs(result) <= printed * (1 + _ABOUT)
    elif _BELOW.search(around):
        near = printed * (1 - _ABOUT) <= abs(result) <= printed
    hedged = bool(_HEDGE.search(around))
    if answer.verdict == RIGHT and not fits:
        if near and hedged:
            answer.marks.append(f"a rough amount: the exact figure is {result:.6g}")
        else:
            answer.faults.append(
                f"the answer is right, but the sum gives {result:.6g} and the draft prints {printed}"
            )
    if (
        answer.verdict == RIGHT
        and len(answer.spots) == 1
        and answer.spots[0].minus
        and _GREW.search(around[-30:])
    ):
        answer.marks.append("the filing shows this number as negative, and the draft speaks of growth")
    if answer.verdict != WRONG:
        return
    answer.correction = f"{abs(result).quantize(step, ROUND_HALF_UP):,}"
    if fits:
        answer.meaning = True
        answer.marks.append(
            "the number itself matches: the objection is about its meaning, so read the reason"
        )
    elif answer.correct and not any(
        same(size, abs(result).quantize(step, ROUND_HALF_UP), figure.decimals)
        or abs(size - abs(result)) <= step
        for size in _sizes(answer.correct)
    ):
        answer.marks.append(f"the model writes {answer.correct!r}, but its sum gives {answer.correction}")
    if len(answer.spots) == 1 and not fits:
        spot = answer.spots[0]
        found = sources[spot.file].others(printed, figure.decimals, spot.line - 1)
        if found:
            answer.why = f"{answer.why} The printed figure stands in: {found[0]}.".strip()


def _sizes(text: str) -> list[Decimal]:
    return [Decimal(one.replace(",", "")) for one in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]


def totals(draft: Draft, figures: list[Figure]) -> dict[int, str]:
    """Totals in a table that don't add up from the rows right above them. No model, no filing."""
    cells: dict[tuple[str, int], Figure] = {}
    for figure in figures:
        found = re.fullmatch(r"(.*cell )([A-Z]+)(\d+)|(Table \d+), row (\d+), column (\d+)", figure.place)
        if found and draft.blocks[figure.block].cell and figure.value is not None:
            column = f"{found[1]}{found[2]}" if found[1] else f"{found[4]} {found[6]}"
            cells[(column, int(found[3] or found[5]))] = figure
    notes = {}
    for (column, row), figure in cells.items():
        label = draft.blocks[figure.block].around.get("row", "")
        if not re.search(r"\btotal\b", label, re.I) or figure.kind == "percent":
            continue
        parts = []
        while (above := cells.get((column, row - 1 - len(parts)))) is not None:
            if re.search(r"\btotal\b", draft.blocks[above.block].around.get("row", ""), re.I):
                break
            parts.append(above)
        added = sum((part.value for part in parts), Decimal(0))
        if len(parts) > 1 and abs(added - figure.value) > figure.step * len(parts) / 2:
            shown_ = (added / Decimal(10) ** figure.power).normalize()
            notes[figure.id] = f"the {len(parts)} rows above add up to {shown_:,f}, not to {figure.printed}"
    return notes


# ---------------------------------------------------------------- the run


def unmarked(found: list[dict[str, Any]], draft: Draft, figures: list[Figure]) -> list[Figure]:
    """Figures that the model saw and the program had not marked. Only what really stands at that place counts."""
    more: list[Figure] = []
    for one in found:
        printed, place = str(one.get("printed") or "").strip(), str(one.get("place") or "").strip("[] ")
        if one.get("id") is not None or not printed:
            continue
        for index, block in enumerate(draft.blocks):
            at = block.text.find(printed) if block.place == place else -1
            if at < 0:
                continue
            if not any(
                f.block == index and f.start < at + len(printed) and at < f.end for f in figures + more
            ):
                more.append(
                    Figure(len(figures) + len(more) + 1, index, at, at + len(printed), place, printed)
                )
            break
    return more


def _answers(found: list[dict[str, Any]], figures: list[Figure]) -> dict[int, Answer]:
    by_id = {figure.id: figure for figure in figures}
    answers = {}
    for one in found:
        try:
            figure = by_id[int(one.get("id"))]
        except (KeyError, TypeError, ValueError):
            continue
        verdict = str(one.get("verdict") or "").replace("’", "'").lower()
        years = one.get("years")
        answers[figure.id] = Answer(
            figure,
            verdict if verdict in VERDICTS else None,
            [n for n in one.get("numbers") or [] if isinstance(n, dict)],
            one.get("calc") if isinstance(one.get("calc"), str) else None,
            int(years) if isinstance(years, int | float) and years > 0 else None,
            bool(one.get("rough")),
            str(one["correct"]) if one.get("correct") is not None else None,
            str(one.get("why") or ""),
        )
    return answers


def _untold(fault: str) -> str:
    """What went wrong, without the value that would be expected: nobody should bend a sum towards it."""
    return (
        "the sum does not give what the verdict says"
        if fault.startswith("the answer is right, but")
        else fault
    )


def _told(figure: Figure, answers: list[Answer]) -> str:
    lines = [f"Figure {figure.id}, printed as {figure.printed!r} ({figure.place}):"]
    if not answers:
        lines.append("- not looked at yet")
    for answer in answers:
        said = answer.verdict or "no answer"
        lines.append(
            f"- one answer: {said}{f', correct is {answer.correct}' if answer.correct else ''}. {answer.why}"
        )
        lines += [f"  fault in its proof: {_untold(fault)}" for fault in answer.faults]
    return "\n".join(lines)


def cause(answers: list[Answer]) -> str:
    """Why a figure needs another look, or nothing."""
    if len(answers) < READINGS or any(one.verdict is None for one in answers):
        return "a reading is missing"
    verdicts = {one.verdict for one in answers}
    if verdicts == {OPEN, NONE}:
        return ""
    if len(verdicts) > 1:
        return "the readings differ"
    if not any(not one.faults for one in answers):
        return "no proof holds"
    results = [abs(one.result) for one in answers if one.result is not None]
    if (
        verdicts == {WRONG}
        and len(results) == 2
        and abs(results[0] - results[1]) > max(results) * Decimal("0.005")
    ):
        return "the corrections differ"
    return ""


def choose(before: list[Answer], look: Answer | None, figure: Figure) -> tuple[Answer, bool]:
    """The verdict that most answers give, with the best proof for it; and whether the answers differed.

    One later look never outvotes two readings that agree. A figure without any answer stays without one."""
    given = [one for one in [look, *before] if one is not None and one.verdict]
    if not given:
        return Answer(figure, faults=["the model gave no answer for this figure"]), False
    votes = Counter(one.verdict for one in given)
    if set(votes) == {OPEN, NONE}:
        return next(one for one in given if one.verdict == OPEN), False
    top = max(votes.values())
    leading = [one for one in given if votes[one.verdict] == top]  # after a tie, the later look comes first
    winner = next((one for one in leading if not one.faults), leading[0]).verdict
    mine = [one for one in given if one.verdict == winner]
    return min(mine, key=lambda one: (len(one.faults), len(one.marks))), len(votes) > 1


def batches(figures: list[Figure], draft: Draft, half: bool) -> list[list[Figure]]:
    """At most BATCH figures, cut where a table or a section ends if one ends nearby. The second reading starts with
    half a batch, so that no figure comes late in both."""

    def part(figure: Figure) -> tuple:
        around = draft.blocks[figure.block].around
        return around.get("table"), around.get("heading"), figure.block if not around.get("table") else None

    found, at = [], 0
    while at < len(figures):
        size = BATCH // 2 if half and not found else BATCH
        end = min(at + size, len(figures))
        if end < len(figures):
            cut = next(
                (
                    n
                    for n in range(end, max(end - size // 3, at + 1), -1)
                    if part(figures[n - 1]) != part(figures[n])
                ),
                end,
            )
            end = cut
        found.append(figures[at:end])
        at = end
    return found


@contextlib.contextmanager
def _pool():
    """After Ctrl-C or a used-up plan the running calls end and are saved; those that wait are dropped."""
    pool = ThreadPoolExecutor(AT_ONCE)
    try:
        yield pool
    finally:
        pool.shutdown(cancel_futures=True)


def run(draft: Draft, snapshot: Snapshot, reader: Reader, tell=lambda line: None) -> Outcome:
    begin = time.monotonic()
    figures = candidates(draft)
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="veriledger-") as place:
        root = Path(place).resolve()
        texts = folder(draft, figures, snapshot, root)
        sources = {name: Source(name, text) for name, text in texts.items()}
        extra: list[dict[str, Any]] = []

        def ask(prompt: str, batch: list[Figure], what: str) -> dict[int, Answer]:
            for _ in range(2):  # a technical failure is tried once more
                try:
                    found = reader.ask(prompt, root)
                    answers = _answers(found, batch)
                    break
                except LimitReached:
                    raise
                except ProviderError as error:
                    failures.append(f"{what}: {error}")
            else:
                return {}
            for answer in answers.values():
                block = draft.blocks[answer.figure.block].text
                prove(answer, sources, block[max(answer.figure.start - 40, 0) : answer.figure.start])
            extra.extend(found)
            tell(f"  {what}: {len(answers)} of {len(batch)} answered, {time.monotonic() - begin:.0f} s")
            return answers

        def first(job: tuple[int, list[Figure]]) -> dict[int, Answer]:
            reading, batch = job
            which = f"the figures {batch[0].id} to {batch[-1].id}, all {len(batch)} of them"
            prompt = TASK.format(name=draft.name, which=which, shape=SHAPE)
            return ask(prompt, batch, f"reading {reading + 1}, figures {batch[0].id}-{batch[-1].id}")

        with _pool() as pool:
            jobs = [(n, batch) for n in range(READINGS) for batch in batches(figures, draft, half=n % 2 == 1)]
            read: dict[int, list[Answer]] = {figure.id: [] for figure in figures}
            for answers in pool.map(first, jobs):
                for number, answer in answers.items():
                    read[number].append(answer)
            more = unmarked(extra, draft, figures)
            figures += more
            read |= {figure.id: [] for figure in more}
            causes = {figure.id: cause(read[figure.id]) for figure in figures}
            unsure = [figure for figure in figures if causes[figure.id]]
            tell(f"  {len(unsure)} of {len(figures)} need another look")

            def second(batch: list[Figure]) -> dict[int, Answer]:
                told = "\n\n".join(_told(figure, read[figure.id]) for figure in batch)
                return ask(
                    AGAIN.format(name=draft.name, open=told, shape=SHAPE),
                    batch,
                    f"another look at {len(batch)}",
                )

            again: dict[int, Answer] = {}
            for answers in pool.map(second, [unsure[at : at + 12] for at in range(0, len(unsure), 12)]):
                again |= answers
    adds_up = totals(draft, figures)
    items = []
    for figure in figures:
        before, looked = read[figure.id], again.get(figure.id)
        answer, disputed = choose(before, looked, figure)
        if causes[figure.id] == "the readings differ" and looked is None:
            answer.marks.append("the two readings differed and the look that should settle it failed")
        if figure.id in adds_up:
            answer.marks.append(f"inside the draft {adds_up[figure.id]}")
        verdicts = [one.verdict for one in before]
        items.append(Checked(answer, verdicts, looked is not None, disputed, causes[figure.id], before))
    return Outcome(items, reader.calls, round(time.monotonic() - begin, 1), reader.tokens, failures)
