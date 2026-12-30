"""Confirms a proof record again: python3 check_record.py FOLDER [--seal SEAL] [--draft FILE]

It asks no model, uses no network and needs only Python. For every figure it finds the quotes in the filings, works the
sum out again and compares the result with what the draft prints. It can't judge whether the right line was chosen:
that is why each record shows its lines. Give it the seal from the signed report, so that a rewritten record is noticed.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation
from pathlib import Path

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?|\.\d+")
ROUGH = Decimal("0.1")  # the widest gap that a word such as "about" allows


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def flat(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[\s|]+", " ", re.sub(r"[‐‑‒–—−]", "-", text)).strip()


def work_out(node: ast.AST, values: dict[str, Decimal]) -> Decimal:
    """+ - * / ( ) and abs() over the numbers of the record, and nothing else."""
    if isinstance(node, ast.Expression):
        return work_out(node.body, values)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Decimal(str(node.value))
    if isinstance(node, ast.Name) and node.id in values:
        return values[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = work_out(node.operand, values)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        a, b = work_out(node.left, values), work_out(node.right, values)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            return a / b
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "abs"
        and len(node.args) == 1
    ):
        return abs(work_out(node.args[0], values))
    raise ValueError("the sum uses something that isn't allowed")


def size(text: str) -> Decimal:
    found = re.search(r"\d+(?:\.\d+)?|\.\d+", str(text).replace(",", ""))
    if not found:
        raise ValueError(f"{text!r} is not a number")
    return Decimal(found[0])


def signed(text: str) -> Decimal:
    return -size(text) if re.match(r"\s*(?:[-−–]|\()", str(text)) else size(text)


def problems(one: dict, filings: dict[str, list[str]]) -> list[str]:
    """What doesn't hold in one record."""
    found = []
    if one["level"] not in ("checked", "located"):
        return found
    if one["value"] is not None and NUMBER.search(one["printed"]):
        unit = 100 if "basis point" in one["printed"] or "bp" in one["printed"] else 1
        if Decimal(one["value"]) * unit not in {size(n) for n in NUMBER.findall(one["printed"])}:
            found.append(f"the record compares {one['value']}, but the draft prints {one['printed']}")
        words = f"{one['around'].get('sentence', '')} {one['around'].get('labels', '')}"
        if flat(one["printed"]) not in flat(words):
            found.append("the figure isn't in its sentence or cell")
    values = {}
    for number in one["numbers"]:
        lines, at = filings.get(number["file"], []), number["line"] - 1
        near = flat(" ".join(lines[at : at + 1 + number["quote"].count("\n") + 40]))
        first = flat(lines[at]) if 0 <= at < len(lines) else ""
        quote = flat(number["quote"])
        place = near.find(quote)
        if not quote or place < 0 or place > len(first):
            found.append(f"line {number['line']} of {number['file']} doesn't hold the quote")
        if size(number["value"]) not in {size(n) for n in NUMBER.findall(number["quote"])}:
            found.append(f"{number['value']} does not stand in its quote")
        values[number["name"]] = signed(number["value"])
    try:
        result = work_out(ast.parse(one["sum"], mode="eval"), values)
        if one["years"]:
            result = (result ** (Decimal(1) / one["years"]) - 1) * 100
    except (ValueError, SyntaxError, TypeError, DivisionByZero, InvalidOperation) as error:
        return [*found, f"the sum can't be worked out: {error}"]
    if abs(result - Decimal(one["result"])) > max(abs(result) * Decimal("1e-9"), Decimal("1e-9")):
        found.append(f"the sum gives {result:.6g}, the record says {Decimal(one['result']):.6g}")
    if one["level"] == "checked" and one["value"] is not None:
        printed, step = Decimal(one["value"]), Decimal(1).scaleb(-one["decimals"])
        rounded = abs(result).quantize(step, ROUND_HALF_UP)
        fits = rounded == printed or abs(abs(result) - printed) < step / 2
        rough = (
            any("rough amount" in note for note in one["notes"])
            and abs(abs(result) - printed) <= printed * ROUGH
        )
        if one["verdict"] == "right" and not fits and not rough:
            found.append(f"called right, but the filings give {rounded}, not {printed}")
        if one["verdict"] == "wrong" and fits:
            found.append("called wrong, but the filings give the printed figure")
        if one["verdict"] == "wrong" and one["correction"] and size(one["correction"]) != rounded:
            found.append(f"the correction says {one['correction']}, the filings give {rounded}")
    return found


def check(
    folder: Path, seal: str | None = None, draft: Path | None = None
) -> tuple[list[str], dict[str, int]]:
    found, count = [], {}
    raw = (folder / "record.jsonl").read_text(encoding="utf-8").splitlines()
    lines = [json.loads(line) for line in raw]
    head, texts = lines[0], {}
    for name, known in head["filings"].items():
        path = folder / "filings" / Path(name).name
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if digest(text) != known:
            found.append(f"the filing {name} was changed or is missing")
        texts[name] = [line for line in text.split("\n") if line.strip()]
    chain = digest(json.dumps(dict(sorted(head["filings"].items()))))
    for number, (line, one) in enumerate(zip(raw, lines, strict=True)):
        if one["before"] != chain:
            found.append(f"record {number}: the line before it was changed, added or removed")
        chain = digest(line)
        if number:
            count[one["level"] or one["verdict"] or "no answer"] = (
                count.get(one["level"] or one["verdict"] or "no answer", 0) + 1
            )
            found += [f"{one['place']}, {one['printed']}: {what}" for what in problems(one, texts)]
    known = seal or ((folder / "seal.txt").read_text().strip() if (folder / "seal.txt").is_file() else None)
    if known != chain:
        found.append("the seal doesn't fit this record")
    if draft and hashlib.sha256(draft.read_bytes()).hexdigest() != head["draft_sha256"]:
        found.append("this is not the draft that was checked")
    return found, count


def main(args: list[str]) -> int:
    def option(name: str) -> str | None:
        return args[args.index(name) + 1] if name in args else None

    if not args or args[0].startswith("-"):
        print(__doc__)
        return 2
    draft = option("--draft")
    found, count = check(Path(args[0]), option("--seal"), Path(draft) if draft else None)
    checked, located = count.get("checked", 0), count.get("located", 0)
    print(f"Sums compared with the draft again: {checked}. Lines found, for a person to compare: {located}.")
    print(f"Without a proof: {sum(count.values()) - checked - located}.")
    print("\n".join(found) if found else "Everything in this record holds.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
