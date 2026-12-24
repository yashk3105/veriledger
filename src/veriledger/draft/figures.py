"""Finds the figures in a draft. Code alone does this; no model takes part.

Every number in the text ends in one of two lists: a figure (which is then checked, or listed as not checked
with a reason), or a number that is no figure, such as a year or a footnote mark, with the reason why. So
nothing disappears without a word.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from decimal import Decimal

from ..parse import MULTIPLES, WORDS, ParseError, _number_words
from .read import Block, Draft

SCALES = {"k": 3, "thousand": 3, "m": 6, "mm": 6, "mn": 6, "mio": 6, "million": 6}
SCALES |= {"b": 9, "bn": 9, "billion": 9, "tn": 12, "trillion": 12}
SCALE_WORDS = {0: "", 3: "thousand", 6: "million", 9: "billion", 12: "trillion"}
CURRENCIES = {
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "¥": "JPY",
}

_AMOUNT = re.compile(
    r"(?P<sign>[-+−–](?=[\s$€£¥(.\d]))?\s?"
    r"(?P<currency>US\$|USD|EUR|GBP|[$€£¥])?\s?"
    r"(?P<open>\()?(?P<inner>[-−]?[$€£¥]?)"
    r"(?P<number>\d[\d,.]*|\.\d+)"
    r"(?:[\s-]?(?P<long>thousand|million|billion|trillion)s?\b"
    r"|\s?(?P<short>mio|mm|mn|bn|tn|[kmb])(?![\w&]))?"
    r"(?:\s?(?P<unit>%|percentage[\s-]points?\b|percent\b|per\s?cent\b|pct\b|ppts?\b|pp\b|basis[\s-]points?\b|bps?\b|"
    r"x(?!\w)|times\b)|\s(?P<after>(?:US\s)?dollars|USD|EUR|GBP|euros?|pounds)\b)?",
    re.IGNORECASE,
)
_COUNT_WORD = "|".join([*WORDS, "hundred"])
_WORDS = re.compile(
    rf"\b(?P<number>(?:an?|{_COUNT_WORD})(?:[\s-](?:and[\s-])?(?:{_COUNT_WORD}|{'|'.join(MULTIPLES)}))*)\b"
    r"(?:\s(?P<unit>percentage\spoints?|percent|per\scent|basis\spoints?|dollars)\b)?",
    re.IGNORECASE,
)
_VAGUE = re.compile(
    r"(?<!\bin\s)\b(?:(?:tens|hundreds|thousands|millions|billions)(?:\sof\s(?:thousands|millions|billions))?\sof\b"
    r"|doubled|tripled|quadrupled|halved|twice|one[\s-]half|(?<!first\s)(?<!second\s)(?<!latter\s)half\sof|a\squarter\sof|three[\s-]quarters"
    r"|(?:one|a|two)[\s-](?:thirds?|fifths?)|one[\s-](?:quarter|tenth)"
    r"|\w+\sand\sa\shalf\s(?:thousand|million|billion|percent))\b",
    re.IGNORECASE,
)
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|"
    r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
_YEAR = r"(?:19|20)\d\d"
_REFERENCE = (
    r"(?:Notes?|Items?|Sections?|Sec\.|§|Parts?|Pages?|p\.|Tables?|Figures?|Fig\.|Exhibits?|Appendix|Annex|Chapter|"
    r"Form|Rule|Topic|ASC|ASU|IFRS|IAS|Level|Phase|Tier|Slide|Sheet|Row|Version|Footnotes?|No\.|Nr\.|Nos\.|"
    r"S&P|Fortune|Dow|Russell|Nasdaq|FTSE|Basel|Article|Windows|Office|Microsoft|Xbox)"
)
_TIME = r"(?:years?|months?|weeks?|days?|hours?|minutes?|quarters?)"
# What a number is when it is no figure. The first that covers it counts.
_NO_FIGURE = [
    ("a web address or e-mail", re.compile(r"\b(?:https?://|www\.)\S+|\S+@\S+\.\w+", re.I)),
    ("a footnote mark", re.compile(r"\[\^?\d{1,3}\]|(?<=[a-z][.,;:])\d{1,2}(?=\s|$)|(?<=[a-z)][”\"])\d{1,2}(?=\s|$)")),  # noqa: E501
    (
        "part of a date",
        re.compile(
            rf"\b{_MONTH}\s\d{{1,2}}(?:st|nd|rd|th)?\b(?:\s?(?:-|–|to)\s?\d{{1,2}}\b)?(?:,?\s{_YEAR})?"
            rf"|\b\d{{1,2}}(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH}(?:,?\s{_YEAR})?\b"
            rf"|\b{_YEAR}-\d\d-\d\d\b|(?<![\d/])\d{{1,2}}/\d{{1,2}}/(?:{_YEAR}|\d\d)\b"
            rf"|\b\d{{1,2}}\.\d{{1,2}}\.{_YEAR}\b|\b\d{{1,2}}:\d\d\b|\b{_MONTH}\s{_YEAR}\b"
        ),
    ),
    (
        "a year",
        re.compile(
            rf"\b(?:FY|CY)?\s?['’]?{_YEAR}\s?[-–/]\s?(?:{_YEAR}|\d\d)\b(?![,.]?\d|%)"
            rf"|(?<![\d$€£,.]){_YEAR}(?:[EAF]\b)?(?![\d%]|[,.]\d|\s?(?:%|percent|thousand|million|billion|[mb]n\b))"
            r"(?!\s(?:employees|people|stores|customers|shares|units|locations|countries|sites|plants|brands|dollars)\b)"
            r"|\b(?:FY|CY)\s?['’]?\d\d\b|['’]\d\d\b(?!\s?%)"
        ),
    ),
    ("a period", re.compile(r"\b[QH][1-4]\b|\b[1-4][QH]\b(?:\s?['’]?\d\d)?")),
    ("a length of time", re.compile(rf"\b\d{{1,3}}(?:\.\d)?(?:\s|-){_TIME}\b", re.I)),
    ("a reference", re.compile(rf"(?:\b|(?<=\W)|^){_REFERENCE}\s\d+[\d.\-]*[A-Za-z]?\b(?:\([a-z0-9]\))*")),
    ("a position in an order", re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I)),
    ("the number of a heading or list item", re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2}){1,3}\.?|\d{1,3}[.)])\s+(?=\D)")),  # noqa: E501
    # 10-K, 3M, COVID-19, A320, B2: digits grown together with letters
    (
        "part of a name",
        re.compile(r"(?<![\w$€£.,])\d+-?[A-Z][A-Za-z]*(?!\w)|\b(?!(?:USD|EUR|GBP)\d)[A-Za-z]+-?\d+[A-Za-z]*\b(?![,.]\d)"),
    ),
    ("a small count in words", re.compile(
        r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?![\s-](?:\w+[\s-])?"
        r"(?:hundred|thousand|million|billion|percent|per\scent|percentage|basis|dollars|thirds?|fifths?|quarters\b))", re.I)),  # noqa: E501
]  # fmt: skip
_CHANGE = re.compile(
    r"\b(?:rose|rise|risen|grew|grown|increas\w+|climb\w+|gain\w+|up|higher|improv\w+|jump\w+|"
    r"fell|fall\w*|declin\w+|decreas\w+|down|lower\w*|dropp?\w*|shr[aiu]nk\w*|reduc\w+|cut)\b",
    re.I,
)
DOWN = re.compile(
    r"\b(?:fell|fall\w*|declin\w+|decreas\w+|down|lower\w*|less|dropp?\w*|shr[aiu]nk\w*|reduc\w+|cut|loss\w*|"
    r"negative|deficit|outflow\w*|used|below|contract\w+|slipp\w+|minus|expense\w*|cost\w*|charge\w*|paid)\b",
    re.I,
)
_ABBREVIATION = re.compile(
    r"(?:\b(?:Inc|Corp|Co|Ltd|vs|approx|No|Nos|U\.S|St|Mr|Ms|Dr|e\.g|i\.e|Fig|Sec|ca)|\b[A-Z])\.$"
)


@dataclass(frozen=True)
class Figure:
    id: int
    block: int  # which block of the draft
    start: int
    end: int
    place: str
    printed: str
    value: Decimal | None = None  # the full amount; percent as points: 12.5% is 12.5
    kind: str = "number"  # "USD" or another currency, "percent", "points", "times", "number"
    power: int = 0  # the scale it is written in
    decimals: int = 0
    problem: str | None = None  # why it can't be checked

    @property
    def step(self) -> Decimal:
        """The worth of the last printed digit."""
        return Decimal(10) ** (self.power - self.decimals)


@dataclass(frozen=True)
class NoFigure:
    place: str
    printed: str
    reason: str


def find(draft: Draft) -> tuple[list[Figure], list[NoFigure]]:
    figures: list[Figure] = []
    others: list[NoFigure] = []
    for index, block in enumerate(draft.blocks):
        found, left = _in_block(index, block)
        others += left
        for figure in found:
            figures.append(replace(figure, id=len(figures) + 1))
    return figures, others


def _in_block(index: int, block: Block) -> tuple[list[Figure], list[NoFigure]]:
    text = block.text
    if block.problem:
        shown = text.strip()[:60]
        return [Figure(0, index, 0, len(text), block.place, shown, problem=block.problem)], []
    taken: list[tuple[int, int, str]] = [(start, end, "a footnote mark") for start, end in block.marks]
    amount_only = block.cell and re.fullmatch(r"\s*[$€£]?\d[\d,.]*\s?[KMB]\s*", text) and text.strip() != "3M"
    for reason, pattern in _NO_FIGURE:
        if amount_only and reason == "part of a name":
            continue
        for match in pattern.finditer(text):
            blank = len(match[0]) - len(match[0].lstrip())
            taken.append((match.start() + blank, match.end(), reason))
    covered: dict[int, str] = {}
    for start, end, reason in taken:
        for at in range(start, end):
            covered.setdefault(at, reason)

    figures: list[Figure] = []
    others: dict[tuple[int, int], NoFigure] = {}
    found = [*_vague(index, block), *_words(index, block)]
    busy = {at for figure in found for at in range(figure.start, figure.end)}
    digits = [
        figure for figure in _digits(index, block, covered) if not busy & set(range(figure.start, figure.end))
    ]
    for figure in sorted([*found, *digits], key=lambda figure: figure.start):
        figures.append(figure)
    seen = {at for figure in figures for at in range(figure.start, figure.end)}
    for start, end, reason in taken:
        if any(covered.get(at) == reason and at not in seen for at in range(start, end)):
            printed = text[start:end].strip()
            if any(a <= start and end <= b and (a, b) != (start, end) for a, b, _ in taken):
                continue
            if re.search(r"\d", printed) or reason == "a small count in words":
                others[start, end] = NoFigure(block.place_at(start), printed[:80], reason)
    # The promise that nothing disappears, kept by the code itself: any digit left over is said.
    known = seen | set(covered)
    for match in re.finditer(r"\d[\d.,]*", text):
        if not known & set(range(match.start(), match.end())):
            others[match.span()] = NoFigure(block.place_at(match.start()), match[0][:80], "part of a name")
    return _ranges(figures, block), [others[key] for key in sorted(others)]


def _digits(index: int, block: Block, covered: dict[int, str]) -> Iterator[Figure]:
    text = block.text
    for match in _AMOUNT.finditer(text):
        start, end = match.start("number"), match.end("number")
        number = match["number"].rstrip(".,")
        if match["long"] is None and match["short"] is None and match["unit"] is None:
            end = start + len(number)
        elif len(number) < len(match["number"]):  # "in 5, million": the word belongs to something else
            end = start + len(number)
        whole = match if end == match.end("number") else None
        if start in covered:
            continue
        before = text[start - 1] if start else ""
        if before.isalpha() and not (match["currency"] or match["inner"]):
            continue
        short, unit = (whole["short"], whole["unit"]) if whole else (None, None)
        long, after = (whole["long"], whole["after"]) if whole else (None, None)
        currency = match["currency"] or match["inner"].strip("-−")
        if short and not currency and short.lower() in ("m", "b", "k", "mm") and not block.cell and not unit:
            if re.match(r"\s", text[match.end("number") : match.start("short")]):
                short = None  # "5 m" can be a length
        scale = (long or short or "").lower()
        first = match.start("number")
        for name in ("sign", "currency", "open", "inner"):
            if match[name]:
                first = min(first, match.start(name))
        last = start + len(number)
        for name, used in (("long", long), ("short", short), ("unit", unit), ("after", after)):
            if used:
                last = max(last, match.end(name))
        closes = bool(match["open"]) and text[last : last + 1] == ")"
        if match["open"] and not closes:
            first = max(first, match.start("open") + 1)
            currency = match["inner"].strip("-−")
        negative = False
        if match["sign"]:
            at = match.start("sign")
            free = at == 0 or text[at - 1] in " \t\n(:|"  # "grew 3-4%": a dash between two numbers
            negative = free and match["sign"] in "-−–" and not text[at + 1 : at + 2].isspace()
            if not negative:
                first = min(
                    match.start(name) for name in ("currency", "open", "inner", "number") if match[name]
                )
                first = max(first, at + 1)
        negative = negative or match["inner"].startswith(("-", "−"))
        if closes:
            if (
                block.cell
                or currency
                or re.search(r"\b(?:was|were|is|of|at|to|by|and)\s*$", text[:first], re.I)
            ):
                negative, last = True, last + 1
                rest = re.match(r"\s?(?:(thousand|million|billion|trillion)\b|(%))", text[last:], re.I)
                if rest and not scale and not unit:  # $(1,143) million
                    scale, unit = (rest[1] or "").lower(), rest[2]
                    last += rest.end()
            else:
                first = match.start("open") + 1  # an aside in brackets, not a negative number
        printed = text[first:last]
        exact = re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?|\.(\d+)", number)
        kind = _kind(unit, currency or (after or ""), block)
        place = block.place_at(start)
        if not exact or len(number) > 30:
            problem = "the number can't be read with certainty (points and commas)"
            yield Figure(0, index, first, last, place, printed, kind=kind, problem=problem)
            continue
        power = SCALES[scale] if scale else 0
        problem = None
        if not power and kind not in ("percent", "points", "times") and block.cell:
            power, problem = _table_scale(block, text)
        if kind in ("EUR", "GBP", "JPY"):
            problem = "it isn't in US dollars"
        value = Decimal(number.replace(",", "")) * Decimal(10) ** power
        decimals = len(exact[1] or exact[2] or "")
        if unit and re.match(r"b", unit, re.I):  # basis points
            value, decimals = value / 100, decimals + 2
        value = -value if negative else value
        yield Figure(0, index, first, last, place, printed, value, kind, power, decimals, problem)


def _kind(unit: str | None, currency: str, block: Block) -> str:
    unit = (unit or "").lower()
    if unit in ("%", "percent", "pct") or re.fullmatch(r"per\s?cent", unit):
        return "percent"
    if unit in ("x", "times"):
        return "times"
    if unit:
        return "points"
    known = CURRENCIES.get(currency.lower())
    if known:
        return known
    word = currency.lower()
    if word:
        return "EUR" if word.startswith("euro") else "GBP" if word.startswith("pound") else "USD"
    if block.cell:
        labels = " ".join(block.around.get(name, "") for name in ("row", "column"))
        if re.search(r"%|\bpercent|\bpct\b|\bmargin\b.*%", labels) and not re.search(
            r"[$€£]|\bmillions?\b", labels
        ):
            return "percent"
    return "number"


_IN_TABLE = re.compile(
    r"\b(?:in\s|USD\s?|US\s?|EUR\s?)?(thousand|million|billion|mn|mm|bn|mio)s?\b|[$€£]\s?(k|m|mn|mm|bn|b)\b"
    r"|\b(?:USD|EUR|GBP)\s?(k|m|b)\b|(?<=[$€£])\s?(000)s?\b|\(\s?(000)s?\s?\)",
    re.I,
)


def _table_scale(block: Block, text: str) -> tuple[int, str | None]:
    """The scale that the heads of a table give, the nearest one first: column, row, then the table."""
    for name in ("column", "row", "table"):
        words = block.around.get(name, "")
        if re.search(r"per[\s-](?:diluted\s|basic\s|common\s)?share|\bEPS\b", words, re.I):
            return 0, None
        powers = set()
        for match in _IN_TABLE.finditer(words):
            unit = next(group for group in match.groups() if group).lower()
            powers.add(3 if unit == "000" else SCALES[unit])
        if len(powers) == 1:
            return powers.pop(), None
        if powers:
            return 0, "the table names more than one scale (thousands, millions, billions)"
    return 0, None


def _words(index: int, block: Block) -> Iterator[Figure]:
    """ "two billion dollars", "twelve percent". A bare "three" is a small count, no figure."""
    for match in _WORDS.finditer(block.text):
        number, unit = match["number"], (match["unit"] or "").lower()
        scaled = re.search(r"\b(?:thousand|million|billion)$", number, re.I)
        if not unit and not re.search(r"\b(?:thousand|million|billion|hundred)\b", number, re.I):
            continue
        if re.search(r"[\d.]\s?$", block.text[: match.start()]):
            continue  # "5 million" is read with its digits
        power = SCALES[scaled[0].lower()] if scaled else 0
        kind = "points" if "points" in unit or "point" in unit else "percent" if "cent" in unit else "number"
        kind = "USD" if unit == "dollars" else kind
        place, value, problem = block.place_at(match.start()), None, None
        try:
            value = Decimal(_number_words(number))
        except ParseError:
            problem = "the number in words can't be read"
        decimals = 0
        if unit.startswith("basis") and value is not None:
            value, decimals = value / 100, 2
        yield Figure(0, index, *match.span(), place, match[0], value, kind, power, decimals, problem)


def _vague(index: int, block: Block) -> Iterator[Figure]:
    for match in _VAGUE.finditer(block.text):
        problem = "a fraction, a multiple or a rough amount in words; it names no exact figure"
        yield Figure(0, index, *match.span(), block.place_at(match.start()), match[0], problem=problem)


def _ranges(figures: list[Figure], block: Block) -> list[Figure]:
    """ "3% to 4%" is one figure that nobody can settle with one sum. "From $4.1 to $4.8 billion" is two, and
    the first is in billions too."""
    done: list[Figure] = []
    text = block.text
    for figure in figures:
        last = done[-1] if done else None
        gap = text[last.end : figure.start] if last else ""
        if last is None or len(gap) > 5 or last.problem or figure.problem:
            done.append(figure)
            continue
        word = gap.strip().lower()
        ahead = text[max(0, last.start - 40) : last.start]
        between = word == "and" and re.search(r"\bbetween\s*$", ahead, re.I)
        money = figure.kind not in ("percent", "points", "times")
        moved = re.search(r"\bby\s*$", ahead, re.I) or (money and _CHANGE.search(ahead))  # "up $2bn to $14bn"
        started = re.search(r"\bfrom\s*$", ahead, re.I)
        bare = last.kind == "number" and last.power == 0
        if bare and figure.kind in ("percent", "points"):
            alike = True
        else:
            alike = last.kind == figure.kind or (bare and figure.kind == "USD")
        dash = word in ("-", "–", "—", "−")
        complete = not (bare or (last.power == 0 and figure.power))
        is_range = alike and (between or dash or (word == "to" and not (moved and complete) and not started))
        if is_range and not block.cell:
            printed = text[last.start : figure.end]
            problem = "a range; the check settles one figure at a time"
            done[-1] = replace(last, end=figure.end, printed=printed, value=None, problem=problem)
            continue
        if word in ("to", "and", "or", ",") and alike and not complete and last.value is not None:
            if last.kind != "number" or last.decimals or word == "to":
                power = figure.power if last.power == 0 else last.power
                value = last.value.scaleb(power - last.power)
                done[-1] = replace(last, value=value, power=power, kind=figure.kind)
        done.append(figure)
    return done


# ---------------------------------------------------------------- words around a figure


def sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence in which the figure stands."""
    left, right = 0, len(text)
    for match in re.finditer(r"[.!?][”\"’)\]\d]{0,3}\s+(?=[A-Z“\"(\d])|\n(?=\s*[-*•]\s)", text):
        dot = match.start() + 1
        if _ABBREVIATION.search(text[max(0, dot - 8) : dot]):
            continue
        if match.end() <= start:
            left = match.end()
        elif match.start() >= end:
            right = dot if text[match.start()] != "\n" else match.start()
            break
    return left, right


def write(figure: Figure, value: Decimal, decimals: int | None = None) -> str:
    """Any amount, in the way this figure is written: "$2 billion", "1.25 percentage points"."""
    places = figure.decimals if decimals is None else decimals
    number = f"{abs(round(value.scaleb(-figure.power), places)):,.{places}f}"
    minus = "-" if value < 0 and re.search(r"[1-9]", number) else ""
    if figure.kind == "percent":
        return f"{minus}{number}%"
    if figure.kind == "points":
        return f"{minus}{number} percentage points"
    if figure.kind == "times":
        return f"{minus}{number} times"
    scale = f" {SCALE_WORDS[figure.power]}" if figure.power else ""
    return f"{minus}{'$' if figure.kind == 'USD' else ''}{number}{scale}"
