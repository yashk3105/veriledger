"""The four tools of the auditor, over one snapshot of filings. Everything they return is data, not advice.

A request that can't be answered as asked raises ToolRefused (or MathRefused) with a readable reason.
"""

from __future__ import annotations

import re
import threading
from bisect import bisect_right
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from . import mathcheck
from .models import Citation, Fact, MathProof, Snippet, Strict, Variable
from .search import MAX_QUERY, Index

if TYPE_CHECKING:
    from .parse import Snapshot

TOO_SHORT = "too short to check"
MIN_QUOTE = 12  # characters after whitespace is normalized
MAX_QUOTE = 5000
MAX_TOP_K = 20
MAX_CONCEPTS = 25
MAX_YEARS = 15
MAX_FACTS = 500

_NUMBER = re.compile(r"(?<![\w.,])(?:\d[\d,]*(?:\.\d+)?|\.\d+)")

YEAR_DAYS = range(350, 381)  # 52 or 53 weeks, or a calendar year
YEAR_END_DRIFT = 10  # days a 52/53-week year end moves around its usual date


class ToolRefused(ValueError):
    """The request can't be answered as asked. The message says why, for the model or person who asked."""


class TooShortToCheck(ToolRefused):
    """The quote may well stand in the filing, but finding it would prove nothing. Not the same as absent."""


class FoundFact(Fact):
    """A Fact that also says whether its filing can be read here, so that a quote can back it up."""

    has_text: bool  # False: the number is known, but its filing isn't in the snapshot


class OriginCheck(Strict):
    """Whether the source named for one variable really holds its value, for the stated period and unit."""

    name: str
    origin: str
    confirmed: bool  # value, period, unit and segment all belong to one reported figure
    value_found: bool
    period_found: bool
    unit_found: bool
    problem: str | None = None


class SourcedProof(MathProof):
    """A MathProof whose `matches` also needs a confirmed source for every variable."""

    calculation_matches: bool  # the arithmetic alone, whatever the sources
    origin_checks: list[OriginCheck]
    problem: str | None = None


class Tools:
    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self._indexes: dict[str, Index] = {}
        self._quotes: dict[str, _QuoteText] = {}
        self._lock = threading.Lock()  # the MCP server calls tools from several threads

    def get_xbrl_facts(
        self,
        cik: int,
        concepts: list[str],
        fiscal_years: list[int],
        dimensions: dict[str, str] | None = None,
    ) -> list[FoundFact]:
        """Full-year amounts and year-end balances, by the dates of the period.

        Fiscal year: year N is the one that ENDS in calendar year N, whatever the company or the SEC's `fy`
        field calls it. Microsoft's 2024 ends on 2024-06-30, TJX's on 2024-02-03. One exception: a year that
        ends on January 1 to 7 belongs to the year before, because it is a 52/53-week December year. The usual
        year-end date comes from the company's 10-Ks. Only periods of 350 to 380 days that end there, and
        balances at that date, are returned; quarters never are.

        Restated values: every filing's value is returned, sorted by concept, period, dimensions and then
        filing date, so an original and a restated amount stand next to each other. Nothing is chosen. Only
        when both sources hold the same figure of the same filing, the inline one alone is returned: it knows
        the printed scale and rounding. In a companyfacts row `decimals` None means unknown, not exact.

        Filing text: `has_text` says whether the fact's filing is in the snapshot. companyfacts also covers
        filings that aren't, and those can't be searched or quoted.

        Dimensions: None or {} gives whole-company facts only. {axis: member} gives facts that carry these
        members; a fact may carry more axes, which its `dimensions` show. The member "*" stands for any, to
        list segments. Prefixes may be left out: "Revenues" finds "us-gaap:Revenues".

        An empty list means that no such fact was reported in the snapshot.
        """
        if not concepts or not fiscal_years:
            raise ToolRefused("name at least one concept and one fiscal year")
        if len(concepts) > MAX_CONCEPTS or len(fiscal_years) > MAX_YEARS:
            raise ToolRefused(f"at most {MAX_CONCEPTS} concepts and {MAX_YEARS} fiscal years in one request")
        try:
            facts = self.snapshot.facts(cik)
        except KeyError:
            raise ToolRefused(f"no company with CIK {cik} in the snapshot. {self._companies()}") from None
        year_ends = self._year_ends(cik, facts)
        years = set(fiscal_years)
        wanted = dimensions or {}
        found = [
            fact
            for fact in facts
            if any(_same_name(concept, fact.concept) for concept in concepts)
            and (_has_members(fact.dimensions, wanted) if wanted else not fact.dimensions)
            and (fact.start is None or (fact.end - fact.start).days + 1 in YEAR_DAYS)
            and fiscal_year(fact.end) in years
            and _is_year_end(fact.end, year_ends)
        ]
        printed = {_figure(fact) for fact in found if fact.source == "inline"}
        kept = [fact for fact in found if fact.source == "inline" or _figure(fact) not in printed]
        if len(kept) > MAX_FACTS:
            raise ToolRefused(
                f"{len(kept)} facts fit, more than {MAX_FACTS}: ask for fewer concepts or years"
            )
        kept.sort(key=lambda fact: (*_place(fact), fact.filed, fact.accession, fact.unit, fact.value))
        readable = {filing.accession for filing in self.snapshot.filings}
        return [FoundFact(**dict(fact), has_text=fact.accession in readable) for fact in kept]

    def search_filing_footnotes(self, accession: str, query: str, top_k: int = 5) -> list[Snippet]:
        """The passages of one filing that fit the query best, notes and all other sections alike."""
        if not query.strip() or len(query) > MAX_QUERY:
            raise ToolRefused(f"the query must have 1 to {MAX_QUERY} characters")
        if not 1 <= top_k <= MAX_TOP_K:
            raise ToolRefused(f"top_k must be from 1 to {MAX_TOP_K}")
        try:
            return self._index(accession).search(query, top_k)
        except ToolRefused:
            raise
        except ValueError as error:
            raise ToolRefused(str(error)) from None

    def verify_accounting_math(
        self,
        expression: str,
        variables: dict[str, Decimal],
        expected: Decimal,
        tolerance_abs: Decimal,
        tolerance_rel: Decimal,
        origins: dict[str, str] | None = None,
    ) -> MathProof:
        """Exact arithmetic; see mathcheck.verify for the rules and for what `matches` means."""
        return mathcheck.verify(expression, variables, expected, tolerance_abs, tolerance_rel, origins)

    def prove_with_sources(
        self,
        expression: str,
        variables: dict[str, Decimal],
        expected: Decimal,
        tolerance_abs: Decimal,
        tolerance_rel: Decimal,
        origins: dict[str, str] | None = None,
    ) -> SourcedProof:
        """verify_accounting_math for a caller whose origins nobody has checked, such as an MCP client.

        An origin names the source and what the value is there, as `origin_of` writes it for a fact:

        - "fact:<concept>@<accession>;period=2023-07-01/2024-06-30;unit=USD", for a balance
          "period=2024-06-30", for a segment also ";members=<axis>=<member>"
        - "quote:<chunk_id>;period=...;unit=...": the passage must print the number, and a tagged fact of the
          same filing must give it this period and unit. A number that the company didn't tag can't be
          confirmed, because code can't tell its period from the text alone.

        `matches` is true only if the calculation matches and every variable is confirmed. A value from the
        claim, one without an origin, and a formula without any variable have no source, so they never match.
        """
        proof = self.verify_accounting_math(
            expression, variables, expected, tolerance_abs, tolerance_rel, origins
        )
        known: dict[str, list[Fact]] = {}
        checks = [self._check_origin(variable, known) for variable in proof.variables]
        open_ones = [f"{check.name}: {check.problem}" for check in checks if not check.confirmed]
        problem = f"origin not confirmed: {'; '.join(open_ones)}" if open_ones else None
        if not checks:
            problem = "origin not confirmed: the expression has no variable, so nothing ties it to a filing"
        values = dict(proof) | {"matches": proof.matches and problem is None}
        return SourcedProof(
            **values, calculation_matches=proof.matches, origin_checks=checks, problem=problem
        )

    def _check_origin(self, variable: Variable, known: dict[str, list[Fact]]) -> OriginCheck:
        source, separator, stated = variable.origin.partition(";")
        kind, _, place = source.partition(":")
        value, holding, problem = variable.value, [], "it comes from the claim or has no source"
        if kind == "fact":
            concept, _, accession = place.rpartition("@")
            facts = [fact for fact in self._facts_of(accession, known) if fact.concept == concept]
            holding = [fact for fact in facts if fact.value == value]
            problem = f"{place} doesn't report {value:f}" if facts else f"there is no fact {place}"
        elif kind == "quote":
            accession = place.rpartition(":")[0]
            passage = self._passage(accession, place)
            printed = printed_numbers(passage or "")
            holding = [
                fact for fact in self._facts_of(accession, known) if passage and prints(fact, value, printed)
            ]
            problem = f"there is no passage {place}"
            if passage is not None:
                problem = f"no tagged figure printed in {place} is {value:f}"
        details = separator + stated
        fitting = {_details(fact) for fact in holding}
        confirmed = details in fitting
        if holding and not confirmed:
            shown = sorted(fitting)
            more = f" and {len(shown) - 3} more" if len(shown) > 3 else ""
            problem = (
                f"the source holds this value as {' or '.join(shown[:3])}{more}, not as {details or 'stated'}"
            )
            if not details:
                problem = f"state what the value is, as the source has it: {' or '.join(shown[:3])}{more}"
        parts = set(stated.split(";"))
        return OriginCheck(
            name=variable.name,
            origin=variable.origin,
            confirmed=confirmed,
            value_found=bool(holding),
            period_found=any(f"period={_period(fact)}" in parts for fact in holding),
            unit_found=any(f"unit={fact.unit}" in parts for fact in holding),
            problem=None if confirmed else problem,
        )

    def _facts_of(self, accession: str, known: dict[str, list[Fact]]) -> list[Fact]:
        """The facts of one filing, also of one that only the company's data file covers."""
        if accession not in known:
            filings = self.snapshot.filings
            own = [filing.cik for filing in filings if filing.accession == accession]
            companies = own or list(dict.fromkeys(filing.cik for filing in filings))
            known[accession] = [
                fact for cik in companies for fact in self.snapshot.facts(cik) if fact.accession == accession
            ]
        return known[accession]

    def _passage(self, accession: str, chunk_id: str) -> str | None:
        if all(filing.accession != accession for filing in self.snapshot.filings):
            return None
        return self._index(accession).passage(chunk_id)

    def _index(self, accession: str) -> Index:
        text = self._text(accession)
        with self._lock:
            if accession not in self._indexes:
                self._indexes[accession] = Index(accession, text, self.snapshot.sections(accession))
            return self._indexes[accession]

    def verify_citation_span(self, accession: str, quoted_text: str) -> Citation:
        """Look for a quote in a filing, character by character.

        Only whitespace is normalized: any run of it, line breaks and non-breaking spaces included, counts as
        one space. Letter case, punctuation, quotation marks and dashes must be the same. The quote may not
        begin or end inside a word or number, so "revenue of $5" isn't found in "revenue of $5.2 billion".

        `start` and `end` are offsets into the filing's original text, of the first place that fits. A quote
        that isn't there comes back with verified=False. A quote that would prove nothing raises
        TooShortToCheck, which doesn't mean that it is absent: shorter than 12 characters, a single word, or
        without letters.
        """
        quote = " ".join(quoted_text.split())
        if len(quote) < MIN_QUOTE:
            raise TooShortToCheck(f"{TOO_SHORT}: {len(quote)} characters, at least {MIN_QUOTE} needed")
        if len(quoted_text) > MAX_QUOTE:
            raise ToolRefused(f"the quote is longer than {MAX_QUOTE} characters")
        if not any(char.isalpha() for char in quote):
            raise TooShortToCheck(
                f"{TOO_SHORT}: only digits and signs, include the words that name the number"
            )
        if " " not in quote:
            raise TooShortToCheck(f"{TOO_SHORT}: a single word, quote the words around it too")
        text = self._text(accession)
        with self._lock:
            if accession not in self._quotes:
                self._quotes[accession] = _QuoteText(text)
            haystack = self._quotes[accession]
        span = haystack.find(quote)
        if span is None:
            return Citation(accession=accession, quote=quoted_text)
        return Citation(accession=accession, quote=quoted_text, start=span[0], end=span[1], verified=True)

    def _text(self, accession: str) -> str:
        try:
            return self.snapshot.text(accession)
        except KeyError:
            known = ", ".join(
                f"{f.accession} ({f.ticker} {f.form} {f.period_end})" for f in self.snapshot.filings
            )
            raise ToolRefused(f"no filing {accession!a:.40} in the snapshot. There are: {known}") from None

    def _companies(self) -> str:
        known = sorted({(f.ticker, f.cik) for f in self.snapshot.filings})
        return "There are: " + ", ".join(f"{ticker} {cik}" for ticker, cik in known)

    def _year_ends(self, cik: int, facts: list[Fact]) -> set[date]:
        """Year-end dates of the 10-Ks; without a 10-K, the most frequent end of a full-year amount."""
        ends = {f.period_end for f in self.snapshot.filings if f.cik == cik and f.form.startswith("10-K")}
        if ends:
            return ends
        full_years = Counter(
            fact.end for fact in facts if fact.start and (fact.end - fact.start).days + 1 in YEAR_DAYS
        )
        return {max(full_years, key=lambda end: (full_years[end], end))} if full_years else set()


def fiscal_year(end: date) -> int:
    """The calendar year in which the fiscal year ends; January 1 to 7 still counts as December."""
    return (end - timedelta(days=7)).year


def _is_year_end(end: date, year_ends: set[date]) -> bool:
    """Within a few days of a known year end, in any year (also across New Year)."""
    for known in year_ends:
        day = min(known.day, 28) if known.month == 2 else known.day
        if any(
            abs((end - date(year, known.month, day)).days) <= YEAR_END_DRIFT
            for year in (end.year - 1, end.year, end.year + 1)
        ):
            return True
    return False


def _place(fact: Fact) -> tuple:
    """What a fact is about: the same place with another value is a restatement."""
    return fact.concept, fact.end, fact.start or date.min, tuple(sorted(fact.dimensions.items()))


def origin_of(fact: Fact) -> str:
    """The origin that names exactly this fact, for prove_with_sources."""
    return f"fact:{fact.concept}@{fact.accession}{_details(fact)}"


def _details(fact: Fact) -> str:
    members = ",".join(f"{axis}={member}" for axis, member in sorted(fact.dimensions.items()))
    return f";period={_period(fact)};unit={fact.unit}" + (f";members={members}" if members else "")


def _period(fact: Fact) -> str:
    return f"{fact.start}/{fact.end}" if fact.start else str(fact.end)


def printed_numbers(text: str) -> set[Decimal]:
    """The numbers in a text as printed; one in brackets is negative, as filings write it."""
    numbers = set()
    for match in _NUMBER.finditer(text):
        negative = text[: match.start()].endswith(("(", "($")) and text.startswith(")", match.end())
        number = Decimal(match[0].replace(",", ""))
        numbers.add(-number if negative else number)
    return numbers


def prints(fact: Fact, value: Decimal, printed: set[Decimal]) -> bool:
    """Whether a passage prints this fact, by the scale of its tag, and `value` is what it says.

    A payment is often tagged as a positive amount and printed in brackets. Both signs are then right.
    """
    if fact.source != "inline" or abs(value) != abs(fact.value):
        return False
    shown = value.scaleb(-fact.scale)
    return shown in printed or (value == fact.value and -shown in printed)


def _figure(fact: Fact) -> tuple:
    """One figure of one filing, whichever source it came from."""
    return *_place(fact), fact.unit, fact.accession


def _same_name(asked: str, name: str) -> bool:
    return asked == name or (":" not in asked and asked == name.rpartition(":")[2])


def _has_members(dimensions: dict[str, str], wanted: dict[str, str]) -> bool:
    return all(
        any(
            _same_name(axis, own_axis) and (member == "*" or _same_name(member, own_member))
            for own_axis, own_member in dimensions.items()
        )
        for axis, member in wanted.items()
    )


class _QuoteText:
    """A text with every run of whitespace as one space, and the way back to the original offsets."""

    def __init__(self, text: str):
        starts, places, parts, position = [], [], [], 0
        for match in re.finditer(r"\S+", text):
            starts.append(match.start())
            places.append(position)
            parts.append(match[0])
            position += len(match[0]) + 1
        self.plain = " ".join(parts)
        self.starts, self.places = starts, places

    def find(self, quote: str) -> tuple[int, int] | None:
        """`quote` must be normalized already. Gives offsets into the original text."""
        at = self.plain.find(quote)
        while at >= 0:
            end = at + len(quote)
            if not (_cuts(self.plain, at) or _cuts(self.plain, end)):
                return self._original(at), self._original(end - 1) + 1
            at = self.plain.find(quote, at + 1)
        return None

    def _original(self, position: int) -> int:
        word = bisect_right(self.places, position) - 1
        return self.starts[word] + position - self.places[word]


def _cuts(text: str, at: int) -> bool:
    """Whether a cut before position `at` would split a word or a number."""
    before, after = text[max(at - 2, 0) : at], text[at : at + 2]
    if not before or not after:
        return False
    if before[-1].isalnum() and after[0].isalnum():
        return True
    # 5|.2 and 5.|2, also with a comma
    return (before[-1].isdigit() and after[0] in ".," and after[1:].isdigit()) or (
        after[0].isdigit() and before[-1] in ".," and before[:-1].isdigit()
    )
