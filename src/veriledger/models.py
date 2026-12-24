"""The data that every part shares. Unknown fields are refused, and every amount is a Decimal."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Verdict(StrEnum):
    VERIFIED = "VERIFIED"
    DISCREPANCY_FOUND = "DISCREPANCY_FOUND"
    ABSTAIN_NEEDS_HUMAN = "ABSTAIN_NEEDS_HUMAN"


class Strength(StrEnum):
    """How much of an answer code could establish by itself."""

    CONFIRMED = "confirmed"
    READ_THE_PROOF = "read the proof"


class RootCause(StrEnum):
    UNIT_SCALE = "unit_scale"
    WRONG_PERIOD = "wrong_period"
    RESTATED = "restated"
    MISSING_ADJUSTMENT = "missing_adjustment"
    WRONG_LINE_ITEM = "wrong_line_item"
    UNEXPLAINED = "unexplained"


class Fact(Strict):
    """One reported number. `value` is the full amount (scale already applied)."""

    concept: str  # "us-gaap:Revenues"
    value: Decimal
    unit: str  # "USD", "shares", "USD/shares", "pure"
    scale: int = 0  # how the filing prints it: 6 = in millions
    decimals: int | None = None  # None: exact if source is "inline", unknown if "companyfacts"
    start: date | None = None  # None = a balance at `end`
    end: date
    dimensions: dict[str, str] = Field(default_factory=dict)  # axis -> member; empty = whole company
    accession: str
    filed: date
    source: Literal["companyfacts", "inline"]


class Snippet(Strict):
    accession: str
    section: str
    chunk_id: str
    start: int  # offsets into the filing's plain text
    end: int
    text: str
    score: float


class Variable(Strict):
    name: str
    value: Decimal
    origin: str  # "fact:<concept>@<accession>", "quote:<chunk_id>" or "claim"


class MathProof(Strict):
    expression: str
    variables: list[Variable]
    computed: Decimal
    expected: Decimal
    delta_abs: Decimal
    delta_rel: Decimal | None  # None when expected is 0
    tolerance_abs: Decimal
    tolerance_rel: Decimal
    matches: bool


class Citation(Strict):
    accession: str
    quote: str
    start: int | None = None
    end: int | None = None
    verified: bool = False


class Figure(Strict):
    """What one number of the proof is, as far as the filing says so."""

    name: str
    value: Decimal
    origin: str
    period: str | None = None
    segment: str | None = None  # segment, product or region of a tagged fact; the row of a table otherwise
    confirmed_by: str | None = None  # "tagged fact", "heading in the filing" or "claim"
    open: str | None = None  # what could not be confirmed


class Usage(Strict):
    calls: int = 0
    input_tokens: int = 0  # all input, cached included
    cached_tokens: int = 0
    cache_write_tokens: int = 0  # part of input_tokens, billed above the input price
    output_tokens: int = 0
    tool_calls: int = 0
    seconds: float = 0.0


class AuditMemo(Strict):
    task_id: str | None = None
    config: str = "A1"
    question: str
    verdict: Verdict
    summary: str
    reported_value: Decimal | None = None  # the figure that the setup says is right
    proofs: list[MathProof] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    strength: Strength | None = None  # None: a person decides
    look_at: str | None = None  # "read the proof": the one thing the reader has to look at
    figures: list[Figure] = Field(default_factory=list)  # the numbers of the first proof
    unchecked: list[str] = Field(default_factory=list)  # other figures of the claim, as it prints them
    root_cause: RootCause | None = None
    confidence: float = Field(ge=0, le=1)
    signals: dict[str, float] = Field(default_factory=dict)
    reason_for_human: str | None = None
    # Set if the model gave no usable answer: "refused", "limit", "timeout", "broken_answer" or
    # "provider_error". The verdict is then no judgement about the claim and must not be scored as one.
    failure: str | None = None
    usage: Usage = Field(default_factory=Usage)


class TraceEvent(Strict):
    run_id: str
    step: int
    state: str
    kind: Literal["state", "tool", "model", "decision", "error"]
    name: str
    input: Any = None
    output: Any = None
    usage: Usage | None = None
    ms: int = 0
    request_hash: str | None = None


class Filing(Strict):
    """One line of data/snapshot/manifest.json."""

    ticker: str
    company: str
    cik: int
    form: str
    accession: str
    period_end: date
    filed: date
    url: str
    fetched_at: str
    file: str  # path below data/snapshot
    sha256: str  # of the uncompressed bytes


Category = Literal["bridge", "segment", "restatement", "scale_identity", "unanswerable"]


class Task(Strict):
    """What a setup may see is `prompt()`. Everything named gold_* is for scoring only."""

    id: str
    category: Category
    question: str
    claim: str
    claim_origin: Literal["filing", "constructed", "question"]
    cik: int
    ticker: str
    accessions: list[str]
    periods: list[str]
    gold_verdict: Verdict
    gold_values: dict[str, Decimal] = Field(default_factory=dict)
    gold_expression: str | None = None
    gold_answer: Decimal | None = None
    tolerance_abs: Decimal = Decimal(0)
    tolerance_rel: Decimal = Decimal(0)
    gold_quotes: list[Citation] = Field(default_factory=list)
    trap_type: str | None = None
    search_record: list[str] = Field(default_factory=list)  # unanswerable tasks: what was looked for
    checked_by: Literal["program", "person"] = "program"

    def prompt(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json", include={"question", "claim", "cik", "ticker", "accessions", "periods"}
        )
