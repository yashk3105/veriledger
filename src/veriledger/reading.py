"""Reads what a printed number is: its scale, its sign, its year and whose number it is.

A claim or a passage of a filing says these things next to the number: in the words around it, or in the
row, the column heading and the scale note of a table. What isn't said there stays None. Nothing is guessed,
and no scale is tried out until something fits.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from .models import Fact, Snippet
from .tools import fiscal_year, printed_numbers, prints

SCALES = {"thousand": 3, "k": 3, "million": 6, "mm": 6, "m": 6, "billion": 9, "bn": 9, "b": 9}
SCALES |= {"trillion": 12, "tn": 12}


class Soft(str):
    """An objection that rests on the wording of the claim alone. `about` names the decision it doubts. It
    stops an answer only if one of the two blind readings disagrees too or is missing."""

    about: str = "row"


def soft(about: str, text: str) -> Soft:
    found = Soft(text)
    found.about = about
    return found


_NUMBER = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"(?:(?:[\s-]?(thousand|million|billion|trillion)|\s?(mm|bn|tn|[kmb]))\b)?",
    re.IGNORECASE,
)
_SCALE_NOTE = re.compile(r"\b(thousand|million|billion)s\b", re.IGNORECASE)
_NO_DIFFERENCE = re.compile(
    r"\b(unchanged|no change|not (?:been )?(?:restated|changed|revised)|no difference)\b", re.IGNORECASE
)
# These words also stand in claims about an amount ("cash balances", "the same period"). Only a claim
# without any amount can mean a difference of 0 by them.
_PERHAPS_NONE = re.compile(r"\b(same|equals?|agrees?|ties?|balances|reconciles?|matches)\b", re.IGNORECASE)

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_YEAR = re.compile(
    rf"(?:({_MONTH})\s+(\d{{1,2}}),?\s+)?(?<![\d,.$-])((?:19|20)\d\d)(?![\d,]*\d|\.\d|\s*(?:thousand|million|billion))",
    re.IGNORECASE,
)
_ISO = re.compile(r"\b((?:19|20)\d\d)-(\d\d)-(\d\d)\b")
_PART_OF_YEAR = re.compile(
    r"\b(quarters?|quarterly|(?:three|six|nine|\d) months|half|months ended|weeks ended)\b", re.IGNORECASE
)
_FULL_YEAR = re.compile(r"\b(twelve|12) months|\b5[23] weeks|fifty-(two|three) weeks", re.IGNORECASE)
_FOOTNOTE = re.compile(r"\((?:[a-z]{1,2}|\*+|[ivx]+)\)|[*†‡]+", re.IGNORECASE)
_AMOUNT_CELL = re.compile(r"[$€£(\s-]*\d[\d,]*(?:\.\d+)?[)%\s]*(?:x|bps|pts?)?[)]*|[—–-]+%?|\$\s*[—–-]+")
# What may stand next to the date in a line that gives the period of the whole table.
_PERIOD_WORDS = set(
    "for the as of at and in fiscal calendar year years ended ending end december twelve months".split()
)
NEGATIVE = re.compile(
    r"\b(loss(?:es)?|lost|deficit|negative|minus|declin\w*|decreas\w*|fell|fall|falls|fallen|falling|drop\w*|"
    r"lower\w*|less(?!\s*:)|below|under|down|reduc\w*|shrank|shrunk|shrink\w*|cut|cuts|outflows?|used|us(?:es|ing)|paid|"
    r"pay|pays|payments?|repa(?:id|y\w*)|repurchas\w*|buybacks?|bought|purchas\w*|spent|spend\w*|"
    r"expenditures?|capex|invested|invests?|dividends?|charges?|deduct\w*|reductions?|eliminat\w*|costs?|"
    r"expenses?|return(?:ed|s) to|distribut\w*|worse\w*|smaller|narrow\w*|short(?:fall)?)\b",
    re.IGNORECASE,
)
_LOSS_BEFORE = re.compile(r"\bloss(?:es)?\b[^.;|]{0,40}$", re.IGNORECASE)
_BEGINNING = re.compile(
    r"\b(beginning|opening|(?:january|july|october|april|february) 1)\b(?!,? (?:19|20)\d\d)", re.IGNORECASE
)
_DATED = re.compile(rf"\b(?:at|as of|on)\s+({_MONTH})\s+(\d{{1,2}}),?\s+((?:19|20)\d\d)\b", re.IGNORECASE)
_BALANCE = re.compile(r"\bbalances?\b", re.IGNORECASE)
_PER_SHARE = re.compile(r"\bper\b.{0,20}\bshare\d?\b|\beps\b", re.IGNORECASE)
_LOOK_BACK = 80  # lines above a row, at most


def amounts(text: str) -> list[tuple[Decimal, Decimal, bool]]:
    """Every number in a text: its full amount, the worth of its last printed digit, and whether a scale word
    stood next to it. Signs are left out, because filings print them in several ways."""
    return [found[1:] for found in _found(text)]


def _found(text: str) -> list[tuple[re.Match, Decimal, Decimal, bool]]:
    found = []
    for match in _NUMBER.finditer(text):
        whole, decimals, long_word, short_word = match.groups()
        word, decimals = long_word or short_word, decimals or ""
        power = Decimal(10) ** SCALES.get((word or "").lower(), 0)
        value = Decimal(whole.replace(",", "") + decimals)
        step = Decimal(10) ** -max(len(decimals) - 1, 0)
        found.append((match, value * power, step * power, bool(word)))
    return found


def speaks_negative(text: str) -> bool:
    """Whether a text speaks of a loss, a decrease or money that goes out. The "(loss)" in "income (loss)"
    only says that the row can hold either."""
    return bool(NEGATIVE.search(re.sub(r"\([^)\d]*\)", " ", text)))


_STEPS = r"\s?(?:bps\b|basis points?\b)|-basis-points?\b"


def _stated(claim: str) -> list[tuple[re.Match, Decimal, Decimal, bool]]:
    """`_found` for a claim, with the worth of the last digit as the claim means it: filings round basis
    points to tens, and "two-thirds" is no 66.7% to the last digit."""
    loose, found = getattr(claim, "loose", {}), []
    for match, amount, step, scaled in _found(claim):
        if re.match(rf"[\s-]?{_STEPS}", claim[match.end() :]) and not match[2] and not amount % 10:
            step = Decimal(10)
        found.append((match, amount, loose.get(amount, step), scaled))
    return found


def basis_points(value: Decimal, claim: str) -> Decimal | None:
    """The claim's figure in basis points, if `value` is one: also 1.6 (percentage points) for "160 basis
    points"."""
    for match, amount, _, _ in _found(claim):
        if amount in (abs(value), abs(value) * 100) and re.match(rf"[\s-]?{_STEPS}", claim[match.end() :]):
            return amount.copy_sign(value)
    return None


def powers_in(text: str) -> set[int]:
    return {SCALES[word.lower()] for word in _SCALE_NOTE.findall(text)}


def in_claim(value: Decimal, claim: str) -> Decimal | None:
    """The worth of the last digit with which the claim states `value`, or None if it doesn't state it."""
    powers = [0, *powers_in(claim)]
    for _, amount, step, scaled in _stated(claim):
        for power in [0] if scaled else powers:
            if amount * Decimal(10) ** power == abs(value):
                return step * Decimal(10) ** power
    if value and basis_points(value, claim) is not None:
        return in_claim(value * 100, claim) / 100
    if value != 0:
        return None
    none = _NO_DIFFERENCE.search(claim) or (_PERHAPS_NONE.search(claim) and not figures_in(claim))
    return Decimal(1) if none else None


def claimed_in_full(value: Decimal, claim: str) -> Decimal:
    """The claimed figure in full, if only the claim's own scale word was left off: 29686 for "$29,686
    million". Any other figure comes back as it is."""
    if in_claim(value, claim) is not None:
        return value
    for amount in getattr(claim, "loose", {}):
        # "Two-thirds" may come as 66.67 or as 0.667.
        for size in (abs(value), abs(value) * 100):
            if abs(size - amount) <= amount / 100:
                return amount.copy_sign(value)
    full = set()
    for match, amount, _, scaled in _found(claim):
        if scaled and Decimal((match[1] + (match[2] or "")).replace(",", "")) == abs(value):
            full.add(amount)
    return full.pop().copy_sign(value) if len(full) == 1 else value


def claimed_negative(value: Decimal, claim: str) -> bool:
    """Whether the claim itself prints this amount below zero: -$8.76 billion, $(8.76) billion, (5.2)%. An
    aside in brackets, "revenue ($8.76 billion)", isn't."""
    for match, amount, _, _ in _found(claim):
        if amount != abs(value):
            continue
        before = claim[: match.start()]
        minus = re.search(r"(?:^|[\s(])[-−–]\s?[$€£]?\s?$|[$€£]\s?[-−–]\s?$", before)
        if minus and not re.search(r"\d\s?[-−–]\s?$|\w\s[-−–]\s$", before):
            return True
        digits = match.start() + len(match[1]) + len(match[2] or "")
        if re.search(r"\([$€£]?\s?$", before) and claim[digits:].startswith(")"):
            return True
    return False


def figures_in(claim: str) -> list[tuple[str, Decimal, Decimal]]:
    """The amounts and percentages a claim states, as printed, in full, and with the worth of the last digit.
    Years, dates, note numbers and small counts are no figures."""
    powers = powers_in(claim)
    found = []
    for match, amount, step, scaled in _stated(claim):
        before, after = claim[: match.start()], claim[match.end() :]
        money = before.rstrip().endswith(("$", "€", "£"))
        share = re.match(
            r"\s?%|[\s-](?:percent|per cent|percentage points?|basis points?)\b|\s?bps\b|\s?times\b", after
        )
        # "3M" and "5G" are names more often than amounts.
        named = match[4] and not (money or match[2] or "," in match[1])
        if named or not (money or share or scaled or "," in match[1] or match[2] or _counts(match, claim)):
            continue
        if powers and not _counts(match, claim) and not scaled and not share and len(powers) == 1:
            power = Decimal(10) ** next(iter(powers))
            amount, step = amount * power, step * power
        shown = ("$" if money else "") + match[0] + (share[0] if share else "")
        found.append((shown.strip(), amount, step))
    return found


_NO_COUNT = re.compile(
    r"\s+(?:days?|weeks?|months?|years?|quarters?|consecutive|basis|and|or|to|in|of|at|for|on|as|by|was|were|"
    r"is|are|from|versus|vs|than|after|before|with|when|annual|report|filing)\b",
    re.IGNORECASE,
)


def _counts(match: re.Match, claim: str) -> bool:
    """A plain number of things: "963 stores"."""
    if match[2] or match[3] or match[4] or "," in match[1] or len(match[1]) < 2:
        return False
    before, after = claim[: match.start()], claim[match.end() :]
    if re.fullmatch(r"(?:19|20)\d\d", match[1]) or re.search(r"(?:\b[A-Za-z]+\.?|[$€£#-])\s?$", before):
        # A date, "Note 12", "Form 10" or an amount. Verbs and a few small words may stand before a count.
        if re.fullmatch(r"(?:19|20)\d\d", match[1]) or not re.search(
            r"\b(?:\w+ed|ran|runs?|had|has|have|was|were|is|are|with|to|of|by|some|about|around|roughly|nearly|"
            r"almost|approximately|over|under|than|operates?|employs?|the|its|at|from|and|or|total|only)\s$",
            before,
            re.IGNORECASE,
        ):
            return False
    return bool(re.match(r"\s+[a-z]{3,}", after)) and not _NO_COUNT.match(after)


def dates_in(text: str) -> list[date]:
    """The full dates that a text names."""
    found = []
    for match in _YEAR.finditer(text):
        if match[1]:
            try:
                found.append(date(int(match[3]), _month(match[1]), int(match[2])))
            except ValueError:
                continue
    return found


def part_of_year(text: str) -> bool:
    return bool(_PART_OF_YEAR.search(text) and not _FULL_YEAR.search(text))


_ROUGHLY = re.compile(
    r"\b(?:about|approximately|around|roughly|nearly|almost|some|close to|circa|"
    r"just (?:over|under))\s+[$€£]?\s?$",
    re.IGNORECASE,
)


def rounded(value: Decimal, claim: str) -> tuple[Decimal, bool] | None:
    """The worth of the last digit that isn't a zero, for a figure that looks rounded, and whether the claim
    says so ("nearly $480 billion")."""
    for match, amount, step, _ in _found(claim):
        if amount != abs(value) or match[2] or amount in getattr(claim, "loose", {}):
            continue
        digits = match[1].replace(",", "")
        kept, said = len(digits.rstrip("0")), bool(_ROUGHLY.search(claim[: match.start()]))
        if kept < len(digits) and kept >= (2 if said else 3):
            return step * 10 ** (len(digits) - kept), said
    return None


_LEANS = re.compile(
    r"(?P<up>more than|over|above|exceed(?:ed|s|ing)|topp(?:ed|ing)|at least|upwards of|north of)|"
    r"(?P<down>less than|fewer than|under|below|at most|short of|shy of)",
    re.IGNORECASE,
)


def leaning(value: Decimal, claim: str) -> int:
    """1 if the claim only says that it is more than `value`, -1 for less, 0 if it states the figure."""
    for match, amount, _, _ in _found(claim):
        if amount != abs(value):
            continue
        before = re.sub(r"[$€£]\s?$", "", claim[: match.start()]).rstrip()
        for found in _LEANS.finditer(before):
            # "$2 billion more than $5 billion" is a difference.
            apart = re.search(r"(?:\d|illion|%|percent|points?|times)\s*$", before[: found.start()])
            if found.end() == len(before) and not apart:
                return 1 if found["up"] else -1
    return 0


# ---------------------------------------------------------------- figures in words

_ONES = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
_WORTH = {word: n for n, word in enumerate((_ONES + " seventeen eighteen nineteen").split(), 1)}
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
_WORTH |= {word: 10 * n for n, word in enumerate(_TENS.split(), 2)}
_DIGIT = "|".join(sorted(_WORTH, key=len, reverse=True))
_UNIT = r"thousand|million|billion|trillion|percent|per cent|percentage points?|basis points?|times"
_SPELLED = re.compile(
    rf"\b(?P<whole>(?:(?:{_DIGIT})(?:[\s-]+hundred(?:\s+and)?)?(?:[\s-]+(?:{_DIGIT}))*|a hundred))"
    rf"(?:\s+point(?P<places>(?:\s+(?:zero|{_DIGIT}))+)|\s+and\s+(?:a|one|three)[\s-]+(?P<part>half|quarters?))?"
    rf"(?=(?P<unit>[\s-]+(?:{_UNIT}))?\b)",
    re.IGNORECASE,
)
_PARTS = {"half": 2, "third": 3, "quarter": 4, "fifth": 5, "sixth": 6, "eighth": 8, "tenth": 10}
_FRACTION = re.compile(
    r"(?<!first )(?<!second )(?<!last )(?<!latter )(?<!other )(?<!final )(?<!and a )\b"
    rf"(?:(?P<n>an?|one|two|three|four|five|seven|nine)[\s-]+)?(?P<part>{'|'.join(_PARTS)})s?\b"
    r"(?=\s+(?:of|its|the|their|that|what|as)\b(?!\s+(?:the\s+)?(?:fiscal|calendar|year|(?:19|20)\d\d))"
    r"|\s*(?:[.,;]|$|in\b|from\b|compared\b|to\b))",
    re.IGNORECASE,
)


class Digits(str):
    """A claim with its figures in digits. `loose`: how much of a figure's size a fraction leaves open."""

    loose: dict[Decimal, Decimal] = {}


def digits(text: str) -> str:
    """ "Fifty-seven billion" as 57 billion, "two-thirds of" as 66.7% of. Other text stays as it is."""

    def spelled(match: re.Match) -> str:
        whole, hundreds = 0, 0
        parts = re.findall(r"[a-z]+", match["whole"].lower())
        if parts == ["a", "hundred"]:
            hundreds = 100
        for word in parts:
            if word == "hundred":
                hundreds, whole = max(whole, 1) * 100, 0
            else:
                whole += _WORTH.get(word, 0)
        whole += hundreds
        if not match["unit"] and whole < 20:
            return match[0]  # "one of its two segments"
        after = ""
        if match["places"]:
            after = "." + "".join(str(_WORTH.get(w, 0)) for w in match["places"].lower().split())
        elif match["part"]:
            size = {"half": ".5", "quarter": ".25", "quarters": ".75"}
            after = size[match["part"].lower()]
        return f"{whole}{after}"

    loose: dict[Decimal, Decimal] = {}

    def fraction(match: re.Match) -> str:
        part, count = _PARTS[match["part"].lower()], (match["n"] or "").lower()
        before = text[: match.start()]
        verbal = re.search(r"\bby\s+(?:\w+\s+){0,3}$", before)
        ends = not re.match(r"\s+(?:of|its|the|their|that|what|as)\b", text[match.end() :])
        if (not count and part != 2) or (ends and not verbal):
            return match[0]
        share = (Decimal(100) * _WORTH.get(count, 1) / part).quantize(Decimal("0.1")).normalize()
        if share >= 100:
            return match[0]
        share = share.quantize(Decimal(1)) if share == share.to_integral_value() else share
        leans = re.search(rf"(?:{_LEANS.pattern})\s+$", before, re.IGNORECASE)
        roughly = _ROUGHLY.search(before)
        loose[share] = share / (50 if leans else 5 if roughly else 10)
        return f"{share:f}%"

    text = re.sub(rf"\bhalf an? ({_UNIT})", r"0.5 \1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:a|one) (billion|trillion)\b", r"1 \1", text, flags=re.IGNORECASE)
    text = _SPELLED.sub(spelled, text)
    found = Digits(_FRACTION.sub(fraction, text))
    found.loose = loose
    return found


_SHORT = {
    r"\bR\s?&\s?D\b": "research and development",
    r"\bSG\s?&\s?A\b": "selling, general and administrative",
    r"\bD\s?&\s?A\b": "depreciation and amortization",
    r"\bFCF\b": "free cash flow",
    r"\bcapex\b": "capital expenditures",
}


def in_full(text: str) -> str:
    """A claim in digits and without the usual abbreviations, as code compares it with the filing."""
    found = digits(text)
    full = str(found)
    for short, long in _SHORT.items():
        full = re.sub(short, long, full, flags=re.IGNORECASE if "capex" in short else 0)
    full = Digits(full)
    full.loose = found.loose
    return full


# ---------------------------------------------------------------- parts of a year

_PART = re.compile(
    r"\b(?:(?P<nth>first|second|third|fourth|final|last|latter)[\s-]+(?P<kind>quarter|half)s?\b"
    r"|Q(?P<q>[1-4])\b|(?P<q2>[1-4])Q|H(?P<h>[12])\b|(?P<each>(?:each|every|per)\s+(?:\w+\s+)?quarter|quarterly)\b)",
    re.IGNORECASE,
)


def parts_in(text: str) -> set[str]:
    """The quarters and halves that a text names: Q1 to Q4, H1, H2, or "each"."""
    found = set()
    for match in _PART.finditer(text):
        if match["each"]:
            found.add("each")
        elif quarter := match["q"] or match["q2"]:
            found.add(f"Q{quarter}")
        elif match["h"]:
            found.add(f"H{match['h']}")
        else:
            half = match["kind"].lower() == "half"
            order = {"first": 1, "second": 2, "third": 3, "fourth": 4, "latter": 2}
            nth = order.get(match["nth"].lower(), 2 if half else 4)
            found.add(f"{'H' if half else 'Q'}{nth}")
    return found


def years_in(text: str) -> list[int]:
    """The years a text names, in their order. A date counts for the fiscal year that ends there."""
    found = [(match.start(), _fiscal(int(match[1]), int(match[2]), int(match[3]))) for match in
             _ISO.finditer(text)]  # fmt: skip
    for match in _YEAR.finditer(_ISO.sub(lambda match: " " * len(match[0]), text)):
        month = match[1] and _month(match[1])
        found.append((match.start(), _fiscal(int(match[3]), month or 6, int(match[2] or 1))))
    return [year for _, year in sorted(found)]


def _month(name: str) -> int:
    return "jan feb mar apr may jun jul aug sep oct nov dec".split().index(name[:3].lower()) + 1


def _fiscal(year: int, month: int, day: int) -> int:
    try:
        return fiscal_year(date(year, month, day))
    except ValueError:
        return year


# ---------------------------------------------------------------- one number in a filing


@dataclass(frozen=True)
class Reading:
    """One place where a passage prints a number. None: the filing doesn't say it there."""

    amount: Decimal  # as printed, without the scale and the sign
    power: int | None = None
    negative: bool = False
    year: int | None = None
    label: str = ""  # the row, or the sentence
    column: str = ""  # the heading of the column without its year, such as "Managed basis"
    around: tuple[str, ...] = ()  # headings over the row that may name a segment
    fact: Fact | None = None  # the tagged fact that is printed here
    why: str = ""  # why the year is unknown
    part: tuple[str, int] | None = None  # the quarter or half that it covers, and of which year

    @property
    def value(self) -> Decimal | None:
        """The full amount with its sign."""
        if self.power is None:
            return None
        value = self.amount * Decimal(10) ** self.power
        return -value if self.negative else value


@dataclass
class _Table:
    year: int | None = None
    power: int | None = None
    other_shares: bool = False  # "in millions, except shares, which are in thousands"
    around: list[str] = field(default_factory=list)
    column: str = ""
    why: str = "no heading over this number names its year"
    part: bool = False  # the column covers less than a year
    parts: list[str] = field(default_factory=list)  # the headings that say so


def read(value: Decimal, snippet: Snippet, text: str, facts: Iterable[Fact]) -> list[Reading]:
    """Every place where the passage prints the digits of `value`, at whatever scale. `text` is the filing the
    passage is from: the heading of a table may stand above the passage. `facts` are that filing's facts."""
    end = text.find("\n", snippet.end)
    lines = text[: end if end >= 0 else len(text)].split("\n")
    first = text.count("\n", 0, snippet.start)
    same = {value.copy_abs()}
    tagged = [fact for fact in facts if fact.source == "inline" and fact.value.copy_abs() in same]
    found = []
    for at in range(first, len(lines)):
        line = lines[at]
        for match, amount, _, scaled in _found(line):
            if not amount or not _same_digits(amount, value):
                continue
            here = _in_table(lines, at, match, amount, scaled) if " | " in line else None
            if here is None:
                here = _in_sentence(line, match, amount, scaled)
                if " | " in line and not scaled:
                    here = replace(here, power=None)  # in the name of a row, away from its columns
            found.append(_with_tag(here, value, line, tagged))
    return found


def _same_digits(amount: Decimal, value: Decimal) -> bool:
    if not value:
        return False
    shift = value.copy_abs().adjusted() - amount.adjusted()
    return shift in (-9, -6, -3, -2, 0, 3, 6, 9, 12) and amount.scaleb(shift) == value.copy_abs()


def full_year(fact: Fact) -> bool:
    """A balance, or a period of about a year."""
    return fact.start is None or 340 <= (fact.end - fact.start).days <= 380


def _with_tag(here: Reading, value: Decimal, line: str, tagged: list[Fact]) -> Reading:
    """A tagged fact with the same number and a related name confirms the scale and the sign, and the year if
    the heading leaves it open."""
    printed = printed_numbers(line)
    here_words = words(" ".join([here.label, *here.around]))
    fitting = []
    for fact in tagged:
        own = value if prints(fact, value, printed) else fact.value
        if prints(fact, own, printed) and here.amount in printed | {-number for number in printed}:
            about = words(" ".join([fact.concept, *fact.dimensions.values()]))
            theirs = words(" ".join(map(spaced, fact.dimensions.values())))
            # Small numbers stand in many places; there the row has to name the fact's segment itself.
            alone = len(here.amount.as_tuple().digits) >= 4
            if here_words & about and (not theirs or theirs & here_words or alone):
                fitting.append((own == value, fact))
    # The heading goes first: a number of another year may be the same by chance.
    if here.year is not None:
        fitting = [item for item in fitting if fiscal_year(item[1].end) == here.year]
    if len({fiscal_year(fact.end) for _, fact in fitting}) != 1:
        return here
    if not any(full_year(fact) for _, fact in fitting):
        return replace(here, year=None, why="it covers less than a year")
    fitting = [item for item in fitting if full_year(item[1])]
    if here.year is None and here.why.startswith("it covers less"):
        return here
    # One or two digits are too few to tell a scale by: 0.7 (percent) isn't a tagged 0.7 billion.
    if here.power is None and len(here.amount.as_tuple().digits) < 3:
        return here
    exact, fact = max(fitting, key=lambda item: (item[0], not item[1].dimensions))
    negative = value < 0 if exact else fact.value < 0
    return replace(here, power=fact.scale, negative=negative, year=fiscal_year(fact.end), fact=fact, why="")


def read_line(lines: list[str], at: int, start: int) -> Reading | None:
    """The number of a table row that begins at `start`, with the headings above it."""
    for match, amount, _, scaled in _found(lines[at]):
        if match.start() == start and amount:
            return _in_table(lines, at, match, amount, scaled)
    return None


def row_cells(line: str) -> list[str]:
    return _cells(line)


def is_data(line: str) -> bool:
    return " | " in line and any(_AMOUNT_CELL.fullmatch(c) and not _only_year(c) for c in _cells(line)[1:])


def printed_cells(line: str) -> list[Decimal | None]:
    """The numbers of a row, as printed and with their signs. None: no number."""
    found = []
    for cell in _cells(line)[1:]:
        number = re.search(r"\d[\d,]*(?:\.\d+)?", cell)
        value = Decimal(number[0].replace(",", "").rstrip(",")) if number else None
        found.append(-value if value is not None and cell.lstrip("$ ").startswith(("(", "-", "−")) else value)
    return found


def _cells(line: str) -> list[str]:
    cells = [cell.strip() for cell in line.split(" | ")]
    return [cells[0], *(cell for cell in cells[1:] if cell and not _FOOTNOTE.fullmatch(cell))]


def _in_table(lines: list[str], at: int, match: re.Match, amount: Decimal, scaled: bool) -> Reading | None:
    line = lines[at]
    cells = _cells(line)
    before = _cells(line[: match.start()] + "#")
    column = len(before) - 2  # the first cell is the name of the row
    if column < 0:
        return None
    cell, label = cells[column + 1], cells[0]
    name = re.sub(r"\([^)]*\)", " ", label)
    table = _heading(lines, at, column, len(cells) - 1)
    part = _part_of_table(table, label)
    dated = [year for *_, year in _DATED.findall(label)]
    if table.part or _PART_OF_YEAR.match(re.sub(r"^(?:first|second|third|fourth) ", "", label, flags=re.I)):
        table.year, table.why = None, "it covers less than a year"
    elif dated and len(set(dated)) == 1:
        table.year = int(dated[0])  # a date in the row's own name beats the column
    elif _BALANCE.search(label) and len(set(years_in(label))) == 1:
        table.year = years_in(label)[0]
    elif table.year and _BEGINNING.search(name):
        if _BALANCE.search(name):
            table.year -= 1
        else:
            table.year, table.why = None, f"the row '{label[:60]}' speaks of a beginning"
    negative = line[: match.start()].rstrip("$ ").endswith(("(", "-", "−", "–"))
    share = re.search(r"\b(rate|margin|ratio|percent(?:age)?)\b|%", name, re.IGNORECASE)
    if scaled:
        power = _power_of(match)
    elif "%" in cell or (_PER_SHARE.search(name) and not re.search(r"\bshares\b", name, re.IGNORECASE)):
        power = 0
    elif share and match[2] and "," not in match[1]:
        power = 0
    elif any(_counted(text) for text in (name, table.column, *table.around[:1])) and _plain_name(name):
        power = 0  # nobody counts those in millions, whatever the table says of its amounts
    elif powers_in(label):
        power = _scale_note(label)
    elif table.other_shares and _counts_shares(name, table.around):
        power = None
    else:
        power = table.power
    digits = Decimal((match[1] + (match[2] or "")).replace(",", ""))
    why = "" if table.year else table.why
    around = tuple(table.around)
    return Reading(digits, power, negative, table.year, label, table.column, around, why=why, part=part)


def _counted(name: str) -> bool:
    """A row, a column or the heading right above counts shops: "Stores in operation at end of period:"."""
    counts = re.search(r"\bstores\b|\brestaurants\b|\bbranches\b", name, re.IGNORECASE)
    return bool(counts) and len(name) < 120 and _plain_name(name) and not powers_in(name)


def _plain_name(name: str) -> bool:
    """It isn't an amount that has to do with shops."""
    return not re.search(
        r"\b(sales|revenues?|costs?|expenses?|income|leases?|assets|value|closing|per|profit|feet|footage)\b",
        name,
        re.IGNORECASE,
    )


def _part_of_table(table: _Table, label: str) -> tuple[str, int] | None:
    said = [*table.parts, label]
    parts = set().union(*map(parts_in, said))
    years = {year for text in said for year in years_in(text)} or ({table.year} if table.year else set())
    return (parts.pop(), years.pop()) if len(parts) == len(years) == 1 else None


def _counts_shares(name: str, around: list[str]) -> bool:
    near = [line for line in around[:3] if "except" not in line.lower()]
    return bool(re.search(r"\bshares\b", " ".join([name, *near]), re.IGNORECASE))


def _power_of(match: re.Match) -> int:
    return SCALES.get((match[3] or match[4] or "").lower(), 0)


def _heading(lines: list[str], at: int, column: int, width: int) -> _Table:
    """Looks up from a row for the year of its column and the scale of its table."""
    table = _Table()
    known, after = False, 0  # known: the search for the year is over
    for up in range(at - 1, max(at - 1 - _LOOK_BACK, -1), -1):
        line = lines[up].strip()
        if not line:
            continue
        if known:
            after += 1
            if after > 6 or (after > 3 and table.power is not None):
                break
        row = " | " in line
        cells = _cells(line) if row else [line]
        if not (row and is_data(line)) and len(line) < 200 and _part_of_year(cells, column, width):
            table.part = True
            table.parts.append(line if not row else " ".join([cells[0], *cells[column + 1 : column + 2]]))
        data = row and any(_AMOUNT_CELL.fullmatch(c) and not _only_year(c) for c in cells[1:])
        prose = not row and (len(line) > 150 or (len(line.split()) > 7 and _introduces(line)))
        if known and data:
            break  # the table above
        if table.power is None and not data and powers_in(line):
            table.power = _scale_note(line)
            table.other_shares = bool(re.search(r"\bexcept\b.*\bshares\b", line, re.IGNORECASE))
        if known:
            if not row and not prose:
                table.around.append(line)
            continue
        if data:
            if _BALANCE.search(cells[0]) and years_in(cells[0]):
                known, table.why = True, "this row stands between two balances"
            continue
        if row:
            table.around.append(cells[0])
            table.column = table.column or _column_name(cells, column, width)
            years, known = _of_column(cells, column, width)
            table.year = years
            if known and years is None:
                table.why = "the columns of this table can't be matched with their years"
            elif known and _PART_OF_YEAR.search(line) and not _FULL_YEAR.search(line):
                table.year, table.why = None, "this column covers less than a year"
        elif prose:
            # The sentence that introduces the table. Above it another table begins.
            years = set(years_in(line))
            table.around.append(line)
            known = True
            if len(years) == 1 and not (_PART_OF_YEAR.search(line) and not _FULL_YEAR.search(line)):
                table.year = years.pop()
        else:
            table.around.append(line)
            years = set(years_in(line))
            rest = re.sub(_MONTH, " ", _YEAR.sub(" ", line), flags=re.IGNORECASE)
            if len(years) == 1 and set(re.findall(r"[a-z]+", rest.lower())) <= _PERIOD_WORDS:
                table.year, known = years.pop(), True
            elif len(years) == 1 and _PART_OF_YEAR.search(line) and not _FULL_YEAR.search(line):
                table.why, known = "this table covers less than a year", True
    return table


def _part_of_year(cells: list[str], column: int, width: int) -> bool:
    """Whether a line of headings says that this column is of a quarter or a half."""
    if not any(_PART_OF_YEAR.search(cell) for cell in cells):
        return False
    if len(cells) > 1 and len(cells) - 1 != width and width % (len(cells) - 1) == 0:
        cells = [cells[0], *(cell for cell in cells[1:] for _ in range(width // (len(cells) - 1)))]
    if len(cells) - 1 == width and any(_PART_OF_YEAR.search(cell) for cell in cells[1:]):
        cells = [cells[column + 1]]
    return any(_PART_OF_YEAR.search(cell) and not _FULL_YEAR.search(cell) for cell in cells)


def _introduces(line: str) -> bool:
    """A sentence, or the words before a table. "Adjustments to reconcile net income to cash:" is a heading
    within one."""
    if line.endswith((".", ";")):
        return True
    return line.endswith(":") and bool(re.search(r"\b(follow\w*|table|below|presents?|shows?)\b", line, re.I))


def _only_year(cell: str) -> bool:
    return bool(re.fullmatch(r"(?:19|20)\d\d", cell))


def _of_column(cells: list[str], column: int, width: int) -> tuple[int | None, bool]:
    """The year of one column, and whether this line of headings settles the question."""
    named = [set(years_in(cell)) for cell in cells]
    # Without a name for the rows the first cell is a column too: "June 30, 2026 | June 30, 2025".
    bare = named[0] and not re.search(r"[a-z]", re.sub(_MONTH, "", cells[0], flags=re.I), re.I)
    columns = named if bare else named[1:]
    each = set().union(*columns) if columns else set()
    if not each:
        # "Year ended December 31, 2025 | Reported | Adjusted"
        return (next(iter(named[0])), True) if len(named[0]) == 1 else (None, False)
    if len(each) == 1 and all(columns):
        return next(iter(each)), True
    if len(columns) == width:
        return (next(iter(columns[column])) if len(columns[column]) == 1 else None), True
    if width % len(columns) == 0 and all(len(years) == 1 for years in columns):
        return next(iter(columns[column // (width // len(columns))])), True
    return None, True


def _column_name(cells: list[str], column: int, width: int) -> str:
    if len(cells) - 1 != width:
        return ""
    name = cells[column + 1]
    return name if re.search(r"[A-Za-z]{3}", _YEAR.sub(" ", name)) and not years_in(name) else ""


def _scale_note(line: str) -> int | None:
    """The scale of a table's amounts. "In millions, except shares, which are in thousands" is millions."""
    powers = powers_in(re.split(r"\bexcept\b", line, maxsplit=1, flags=re.IGNORECASE)[0])
    return powers.pop() if len(powers) == 1 else None


def _in_sentence(line: str, match: re.Match, amount: Decimal, scaled: bool) -> Reading:
    begin = max((m.end() for m in re.finditer(r"[.;]\s+(?=[A-Z(•])", line[: match.start()])), default=0)
    ending = re.search(r"[.;]\s+(?=[A-Z(•])", line[match.end() :])
    end = match.end() + ending.start() + 1 if ending else len(line)
    sentence = line[begin:end]
    digits = Decimal((match[1] + (match[2] or "")).replace(",", ""))
    power = _power_of(match)
    if not scaled and re.match(
        r"[^.;|]{0,60}?(?:,| and| to| or)\s*\$?\s?[\d.,]+\s*(?:thousand|million|billion|trillion)",
        line[match.end() : end],
        re.IGNORECASE,
    ):
        power = None  # "$1.2 and $1.4 billion"
    money = line[: match.start()].rstrip("( ").endswith("$")
    if not scaled and money and amount < 10**6 and not re.match(r"\s*(?:per|a)\b", line[match.end() :]):
        power = None  # some companies leave "million" out in their sentences too
    year, why = _year_of_sentence(sentence, match.start() - begin, match.end() - begin)
    before = line[begin : match.start()]
    negative = before.rstrip("$ ").endswith(("(", "−")) or bool(_LOSS_BEFORE.search(before))
    part = _part_of_sentence(sentence, match.start() - begin, match.end() - begin)
    return Reading(digits, power, negative, year, sentence.strip()[:400], why=why, part=part)


def _part_of_sentence(sentence: str, start: int, end: int) -> tuple[str, int] | None:
    """The quarter or half that a number belongs to: named after it, before it, or once in the sentence."""
    if not parts_in(sentence):
        return None
    numbers = _numbers_of(sentence)
    before = max((m.end() for m in numbers if m.end() <= start), default=0)
    after = min((m.start() for m in numbers if m.start() >= end), default=len(sentence))
    for text in (sentence[end:after], sentence[before:start], sentence):
        parts, years = parts_in(text), set(years_in(text))
        if parts:
            return (parts.pop(), years.pop()) if len(parts) == len(years) == 1 else None
    return None


def _numbers_of(sentence: str) -> list[re.Match]:
    return [m for m, *_ in _found(sentence) if m[3] or m[4] or "," in m[1] or m[2] or
            sentence[: m.start()].endswith("$") or sentence[m.end() :].startswith("%")]  # fmt: skip


def _same_order(numbers: list[re.Match], sentence: str) -> bool:
    """ "At the ends of 2025 and 2024 there were 65,900 and 69,700": first all years, then all numbers."""
    years = [match.start() for match in _YEAR.finditer(sentence)]
    return len(years) == len(numbers) > 1 and max(years) < numbers[0].start()


def _year_of_sentence(sentence: str, start: int, end: int) -> tuple[int | None, str]:
    if _PART_OF_YEAR.search(sentence) and not _FULL_YEAR.search(sentence):
        return None, "the sentence speaks of a part of a year"
    years = years_in(sentence)
    if not years:
        return None, "the sentence names no year"
    if len(set(years)) == 1:
        return years[0], ""
    numbers = _numbers_of(sentence)
    place = next((i for i, m in enumerate(numbers) if m.start() == start), None)
    if place is not None:
        listed = sentence.lower().find("respectively")
        if listed > start:
            numbers = [match for match in numbers if match.start() < listed]
        if len(numbers) == len(years) and (
            "respectively" in sentence.lower() or _same_order(numbers, sentence)
        ):
            return years[place], ""
        after = numbers[place + 1].start() if place + 1 < len(numbers) else len(sentence)
        near = years_in(sentence[end:after])
        if len(near) == 1:
            return near[0], ""
        first = years_in(sentence[:start])
        if not near and place == 0 and len(first) == 1:
            return first[0], ""
    return None, "the sentence names several years"


# ---------------------------------------------------------------- names

_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_NOISE = set(
    "a an and as at by for from in including excluding of on or other the to total net with member segment "
    "segments axis us gaap amount amounts value current noncurrent year years fiscal ended december company "
    "its per continuing operations operating reported adjusted non percent rate share".split()
)
_ALIKE = [
    "revenue sale turnover billing",
    "income earning earned profit loss margin",
    "cost expense spending spent charge overhead spend",
    "debt borrowing note loan obligation leverage payable",
    "property plant equipment ppe",
    "expenditure capex acquire invest payment purchase paid",
    "repurchase buyback treasury bought",
    "dividend payout",
    "equity shareholder stockholder shareowner",
    "employee headcount staff people worker",
    "inventory stock",
    "tax",
    "united domestic home american",
    "abroad international foreign outside overseas",
    "receivable owed",
    "intangible patent brand trademark",
]
_GROUP = {word: line.split()[0] for line in _ALIKE for word in line.split()}


# A basis that differs from the reported figures.
ADJUSTED = re.compile(
    r"\b(adjusted|core|managed|non-GAAP|organic|comparable|underlying|normali[sz]ed|constant[- ]currency)\b",
    re.IGNORECASE,
)


def basis_in(text: str) -> re.Match | None:
    """The adjusted basis that a claim asks for. "Reported, not organic" asks for none."""
    against = r"\b(?:not|rather than|instead of|as opposed to|unlike|and not|versus|vs\.?)\s+"
    plain = re.sub(
        rf"{against}(?:(?:the|an?|on|its)\s+)*{ADJUSTED.pattern}(?: basis)?",
        lambda match: " " * len(match[0]),
        text,
        flags=re.IGNORECASE,
    )
    if says_reported(text) and "[figure]" in plain:
        # Of two clauses the one with the figure counts.
        plain = next(part for part in re.split(r"[,;]| while | but | whereas ", plain) if "[figure]" in part)
    return ADJUSTED.search(plain)


def says_reported(text: str) -> bool:
    """The claim asks for the reported basis. "3M reported a margin" only says who said it."""
    return bool(
        re.search(
            r"(?:^|['’]s\s|\b(?:the|its|their|as|an?|in|of)[\s-])reported\b(?! (?:by|that|in|for|an?)\b)|"
            r"\breported basis\b|(?<!non-)\bGAAP\b",
            text,
            re.IGNORECASE,
        )
    )


def words(text: str) -> set[str]:
    """The words that say what a number is about, in one form for the usual synonyms."""
    text = re.sub(r"\bNonUs\w*|\bnon-U\.?S\.?", " foreign ", text)
    text = re.sub(r"\bPP&E\b", " property ", text)
    text = re.sub(
        r"\bcapital (?:expenditures?|spending|outlays?)\b", " expenditure property ", text, flags=re.I
    )
    text = re.sub(r"\bcountry:US\b|\bUSMember\b|\bU\.S\.|\bUS\b", " united ", text)
    found = set()
    for word in _CAMEL.findall(text.replace("’", "'")):
        word = word.lower()
        if len(word) < 2 or word in _NOISE:
            continue
        word = word[:-3] + "y" if word.endswith("ies") else word.rstrip("s") if len(word) > 3 else word
        if word not in _NOISE:
            found.add(_GROUP.get(word, word))
    return found


def every_word(text: str) -> set[str]:
    """Also the small words that tell rows apart: "Other current assets", "Total current assets"."""
    found = set()
    for word in re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", " ", text).lower()):
        if len(word) > 2 and word not in ("the", "and", "for", "from", "with", "was", "were"):
            word = word[:-3] + "y" if word.endswith("ies") else word.rstrip("s") if len(word) > 3 else word
            found.add(_GROUP.get(word, word))
    return found


def spaced(name: str) -> str:
    """ "us-gaap:NetIncomeLoss" as words, for the same patterns as a line of text."""
    name = name.rpartition(":")[2].replace("NonUs", "non-U.S. ")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)


def member_name(member: str) -> str:
    """ "x:SafetyAndIndustrialSegmentMember" is "Safety And Industrial"."""
    name = re.sub(r"(?<=[a-z])and(?=[A-Z])", "And", member.rpartition(":")[2])
    while name != (name := re.sub(r"(?:Member|Segments?|Domain|Report(?:able|ing))$", "", name)):
        pass
    return " ".join(_CAMEL.findall(name))


def names_member(text: str, member: str) -> bool:
    """Whether a text names a segment, written as a name with capitals and not as common words."""
    return named_as(text, member) is not None


def named_as(text: str, member: str) -> str | None:
    """The segment's name as the text writes it."""
    parts = [part for part in member_name(member).split() if part.lower() != "and"]
    if len("".join(parts)) < 6:
        return None
    pattern = r"\b" + r"[\s,]*(?:(?:and|&)\s+)?".join(map(re.escape, parts)) + r"\b"
    for match in re.finditer(pattern, text, re.IGNORECASE):
        if all(word[0].isupper() for word in re.findall(r"[^\W\d_]+", match[0]) if word != "and"):
            return match[0]
    # "CCB" for Consumer & Community Banking.
    if len(parts) > 2 and (short := re.search(rf"\b{''.join(part[0] for part in parts).upper()}\b", text)):
        return short[0]
    return None
