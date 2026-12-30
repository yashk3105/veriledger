"""Exact arithmetic for a proof. An expression is read, checked and walked; it is never run as code.

`ast.parse` only builds a syntax tree. The walk below knows a short list of node types and refuses the
rest, so there is nothing to escape from: no attributes, no indexing, no calls but `abs`, `sum`, `round`.
"""

from __future__ import annotations

import ast
import decimal
import keyword
import re
from decimal import Decimal

from .models import MathProof, Variable

MAX_LENGTH = 1000  # characters
MAX_NODES = 200
MAX_DEPTH = 60  # a + b + c + ... nests one level per term
MAX_BRACKETS = 20
MAX_VARIABLES = 60
MAX_DIGITS = 34  # in one number
MAX_MAGNITUDE = 30  # one number is below 10^31, with at most 30 decimal places
RESULT_DIGITS = 40
RESULT_PLACES = 30

FUNCTIONS = ("abs", "sum", "round")

# 60 digits while calculating and 40 in the answer: the 20 spare digits absorb the rounding of a division,
# so that a / 3 * 3 is a again. Overflow and underflow raise instead of giving infinity or 0.
_CONTEXT = decimal.Context(
    prec=60,
    rounding=decimal.ROUND_HALF_EVEN,
    Emin=-400,
    Emax=400,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[
        decimal.InvalidOperation,
        decimal.DivisionByZero,
        decimal.Overflow,
        decimal.Underflow,
        decimal.FloatOperation,
    ],
)
_ALLOWED_TEXT = re.compile(r"[A-Za-z0-9_+\-*/()\[\]., ]*")
_NUMBER = re.compile(r"\d+(?:\.\d*)?|\.\d+")
_AMOUNT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
_THOUSANDS = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?!\w)")
_ORIGIN = re.compile(r"claim|(?:fact|quote):\S.*", re.DOTALL)


class MathRefused(ValueError):
    """The expression or a value is outside what the checker accepts. The message says what to change."""


def verify(
    expression: str,
    variables: dict[str, Decimal],
    expected: Decimal,
    tolerance_abs: Decimal,
    tolerance_rel: Decimal,
    origins: dict[str, str] | None = None,
) -> MathProof:
    """Calculate `expression` exactly and compare the result with `expected`.

    With delta = |computed - expected|, `matches` is true when AT LEAST ONE of these holds:

    - absolute: delta <= tolerance_abs
    - relative: delta <= tolerance_rel * |expected|   (0.005 means 0.5 percent of the expected value)

    Both limits are inclusive. When `expected` is 0 the relative limit is 0, so only an exact 0 or the
    absolute tolerance can match, and `delta_rel` is None. The comparison never uses the rounded `delta_rel`.

    `delta_abs` has no sign. `delta_rel` is delta / |expected|, rounded to 12 digits for display.
    `computed` is rounded to 40 digits and 30 decimal places, which only an endless division reaches.
    `round(x)` and `round(x, places)` round halves away from zero, as filings do (Python rounds 2.5 to 2).
    `sum` adds its arguments, `sum(a, b)`, or one bracketed list, `sum([a, b])`.

    Refused are also a variable that cancels out, and an absolute tolerance above half of the expected figure
    (above half of the largest variable if 0 is expected).

    Values may be Decimal, int or plain text such as "8384000000"; a float is refused, because it has
    already lost the exact amount. A variable without an entry in `origins` counts as "claim".
    """
    values = _variables(variables)
    origins = origins or {}
    for name, origin in origins.items():
        if name not in values:
            raise MathRefused(f"origins names {_show(name)}, which is not a variable")
        if not isinstance(origin, str) or not _ORIGIN.fullmatch(origin):
            raise MathRefused(f"the origin of {name} must be 'claim', 'fact:...' or 'quote:...'")
    goal = _amount(expected, "expected")
    limit_abs = _amount(tolerance_abs, "tolerance_abs")
    limit_rel = _amount(tolerance_rel, "tolerance_rel")
    if limit_abs < 0 or limit_rel < 0:
        raise MathRefused("a tolerance can't be negative")
    if limit_rel >= 1:
        raise MathRefused("tolerance_rel is a share of the expected value and must be below 1: 0.5% is 0.005")

    room = max([abs(goal), *(abs(value) for value in values.values())]) if not goal else abs(goal)
    if limit_abs > room / 2:
        raise MathRefused(f"tolerance_abs is too large: at most half of {room:f}, or any figure would match")

    tree = _parse(expression)
    walker = _Walker(expression.strip(), values)
    try:
        computed = _settle(walker.value(tree, 1))
        unused = [name for name in values if name not in walker.used]
        if unused:
            raise MathRefused(f"not used in the expression: {', '.join(unused)}")
        idle = _without_effect(tree, expression.strip(), values)
        if idle:
            raise MathRefused(f"no effect on the result, it cancels out: {', '.join(idle)}")
        delta = abs(_CONTEXT.subtract(computed, goal))
        size = abs(goal)
        matches = delta <= limit_abs or delta <= _CONTEXT.multiply(limit_rel, size)
        delta_rel = None
        if size:
            delta_rel = _plain(decimal.Context(prec=12).divide(delta, size))
    except decimal.DivisionByZero:
        raise MathRefused("division by zero") from None
    except (decimal.Overflow, decimal.Underflow):
        raise MathRefused("a number on the way is too large or too small") from None
    except decimal.InvalidOperation:
        raise MathRefused("the calculation has no defined result") from None
    return MathProof(
        expression=expression,
        variables=[Variable(name=n, value=v, origin=origins.get(n, "claim")) for n, v in values.items()],
        computed=computed,
        expected=goal,
        delta_abs=_plain(delta),
        delta_rel=delta_rel,
        tolerance_abs=limit_abs,
        tolerance_rel=limit_rel,
        matches=matches,
    )


def _without_effect(tree: ast.expr, text: str, values: dict[str, Decimal]) -> list[str]:
    """Names that stand in the expression and don't matter, as in a - a + b or a / a * 100. Such a proof would
    name a source that proves nothing. Tried with made-up values, so that no real 0 looks like it."""
    trial = {
        name: (abs(value) or Decimal(1)) * (1 + Decimal(number * number + 7) / 1000)
        for number, (name, value) in enumerate(values.items())
    }

    def result(changed: dict[str, Decimal]) -> Decimal | None:
        try:
            return _settle(_Walker(text, changed).value(tree, 1))
        except (decimal.DecimalException, MathRefused):
            return None

    usual = result(trial)
    if usual is None:
        return []
    return [name for name in trial if _same(usual, result(trial | {name: trial[name] * 3}))]


def _same(a: Decimal, b: Decimal | None) -> bool:
    """Equal but for what an endless division leaves behind."""
    return b is not None and abs(a - b) <= max(abs(a), Decimal(1)).scaleb(-20)


def _show(text: object) -> str:
    """Foreign text for a message: short, on one line, look-alike letters visible as escapes."""
    shown = ascii(text)
    return shown if len(shown) <= 60 else shown[:57] + "..."


def _amount(value: object, what: str) -> Decimal:
    if isinstance(value, str) and _AMOUNT.fullmatch(value) and value.isascii() and len(value) <= 80:
        value = Decimal(value)
    elif isinstance(value, int) and not isinstance(value, bool) and abs(value) < 10**MAX_DIGITS:
        value = Decimal(value)
    if not isinstance(value, Decimal):
        raise MathRefused(f"{what} must be an exact decimal number, as Decimal, int or text without commas")
    if not value.is_finite():
        raise MathRefused(f"{what} must be a finite number")
    _, digits, exponent = value.as_tuple()
    if len(digits) > MAX_DIGITS:
        raise MathRefused(f"{what} has more than {MAX_DIGITS} digits")
    if exponent < -MAX_MAGNITUDE or exponent > MAX_MAGNITUDE or value.adjusted() > MAX_MAGNITUDE:
        raise MathRefused(f"{what} is too large or too small")
    return _plain(value)


def _variables(variables: dict[str, Decimal]) -> dict[str, Decimal]:
    if not isinstance(variables, dict):
        raise MathRefused("variables must map names to numbers")
    if len(variables) > MAX_VARIABLES:
        raise MathRefused(f"more than {MAX_VARIABLES} variables")
    for name in variables:
        if not isinstance(name, str) or not _NAME.fullmatch(name) or keyword.iskeyword(name):
            raise MathRefused(f"{_show(name)} can't be a variable name: use plain letters, digits and _")
        if name in FUNCTIONS:
            raise MathRefused(f"{name} is a function and can't be a variable name")
    return {name: _amount(value, name) for name, value in variables.items()}


def _parse(expression: str) -> ast.expr:
    if not isinstance(expression, str) or not expression.strip():
        raise MathRefused("the expression is empty")
    if len(expression) > MAX_LENGTH:
        raise MathRefused(f"the expression is longer than {MAX_LENGTH} characters")
    text = expression.strip()
    if not _ALLOWED_TEXT.fullmatch(text):
        bad = next(char for char in text if not _ALLOWED_TEXT.fullmatch(char))
        raise MathRefused(f"character {_show(bad)} is not allowed: only names, numbers, + - * / and brackets")
    if _THOUSANDS.search(text):
        raise MathRefused("write numbers without thousands separators, and put a space after a comma")
    depth = 0
    for char in text:
        depth += (char in "([") - (char in ")]")
        if depth > MAX_BRACKETS:
            raise MathRefused(f"more than {MAX_BRACKETS} brackets inside each other")
    try:
        return ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise MathRefused("the expression can't be read: check brackets and operators") from None


class _Walker:
    def __init__(self, text: str, values: dict[str, Decimal]):
        self.text = text
        self.values = values
        self.used: set[str] = set()
        self.nodes = 0

    def value(self, node: ast.expr, depth: int) -> Decimal:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise MathRefused(f"the expression has more than {MAX_NODES} parts")
        if depth > MAX_DEPTH:
            raise MathRefused(f"the expression is nested deeper than {MAX_DEPTH} levels")
        match node:
            case ast.Constant():
                return self.number(node)
            case ast.Name(id=name):
                if name not in self.values:
                    hint = " (it is a function and needs brackets)" if name in FUNCTIONS else ""
                    raise MathRefused(f"unknown name {_show(name)}{hint}")
                self.used.add(name)
                return self.values[name]
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                return _CONTEXT.minus(self.value(operand, depth + 1))
            case ast.BinOp(left=left, op=op, right=right):
                return self.operation(op, left, right, depth)
            case ast.Call():
                return self.call(node, depth)
        raise MathRefused(
            f"{type(node).__name__} is not allowed: use names, numbers, + - * /, abs, sum, round"
        )

    def number(self, node: ast.Constant) -> Decimal:
        # From the text, because the parsed constant is a float.
        source = self.text[node.col_offset : node.end_col_offset]
        if not _NUMBER.fullmatch(source):
            raise MathRefused(f"{_show(source)} is not a plain number: write all digits, no exponent or _")
        return _amount(source, "a number in the expression")

    def operation(self, op: ast.operator, left: ast.expr, right: ast.expr, depth: int) -> Decimal:
        if not isinstance(op, ast.Add | ast.Sub | ast.Mult | ast.Div):
            raise MathRefused(f"the operator {type(op).__name__} is not allowed: only + - * /")
        a, b = self.value(left, depth + 1), self.value(right, depth + 1)
        match op:
            case ast.Add():
                return _CONTEXT.add(a, b)
            case ast.Sub():
                return _CONTEXT.subtract(a, b)
            case ast.Mult():
                return _CONTEXT.multiply(a, b)
        # What an endless division leaves behind, as in 1 / (a / 3 * 3 - a), is a zero.
        if not _settle(b):
            raise MathRefused("division by zero")
        return _CONTEXT.divide(a, b)

    def call(self, node: ast.Call, depth: int) -> Decimal:
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
            raise MathRefused("only abs, sum and round can be called")
        name, args = node.func.id, node.args
        if node.keywords:
            raise MathRefused(f"{name} takes no named arguments")
        if name == "sum":
            if len(args) == 1 and isinstance(args[0], ast.List | ast.Tuple):
                args = args[0].elts
            if not args:
                raise MathRefused("sum needs at least one value")
            total = Decimal(0)
            for arg in args:
                total = _CONTEXT.add(total, self.value(arg, depth + 1))
            return total
        if name == "abs":
            if len(args) != 1:
                raise MathRefused("abs takes one value")
            return _CONTEXT.abs(self.value(args[0], depth + 1))
        if len(args) not in (1, 2):
            raise MathRefused("round takes a value and, if needed, the number of decimal places")
        places = self.places(args[1]) if len(args) == 2 else 0
        value = _settle(self.value(args[0], depth + 1))
        step = Decimal((0, (1,), -places))
        return _plain(value.quantize(step, rounding=decimal.ROUND_HALF_UP, context=_CONTEXT))

    def places(self, node: ast.expr) -> int:
        negative = isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
        digits = node.operand if negative else node
        if isinstance(digits, ast.Constant) and type(digits.value) is int and digits.value <= 12:
            return -digits.value if negative else digits.value
        raise MathRefused("the places in round must be a whole number from -12 to 12")


def _settle(value: Decimal) -> Decimal:
    """Drop the spare digits: at most 40 digits and 30 decimal places."""
    settled = decimal.Context(prec=RESULT_DIGITS, Emin=-400, Emax=400).plus(value)
    if settled.as_tuple().exponent < -RESULT_PLACES:
        settled = settled.quantize(Decimal((0, (1,), -RESULT_PLACES)), context=_CONTEXT)
    return _plain(settled if settled == value else settled.normalize(_CONTEXT))


def as_input(result: Decimal) -> Decimal:
    """A result as a number that `verify` takes: rounded half to even to 34 digits and 30 decimal places. An
    endless division leaves up to 40 digits."""
    result = decimal.Context(prec=MAX_DIGITS, rounding=decimal.ROUND_HALF_EVEN).plus(result)
    if result.as_tuple().exponent < -MAX_MAGNITUDE:
        result = result.quantize(Decimal((0, (1,), -MAX_MAGNITUDE)), context=_CONTEXT)
    return _plain(result)


def _plain(value: Decimal) -> Decimal:
    """Without exponent notation and without a negative zero."""
    if value.as_tuple().exponent > 0:
        value = value.quantize(Decimal(1), context=decimal.Context(prec=500, Emin=-500, Emax=500))
    return abs(value) if not value else value
