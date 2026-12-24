"""Compares finished checks of the two test drafts with their key.

    veriledger check evals/drafts --out RUN
    python evals/score.py RUN

The drafts are invented, the filings are real, and the mistakes were put in on purpose. The key was fixed before the
program saw the drafts. A figure is looked up by its place and its text; one that isn't listed counts as missed.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS = {"right": "right", "looks right": "right", "wrong": "wrong", "looks wrong": "wrong"}


def plain(text: object) -> str:
    text = str(text).lower().replace("−", "-").replace("–", "-").replace("’", "'")
    return " ".join(re.sub(r"[()\[\]\"“”]", " ", text).split())


def digits(text: object) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?", str(text).replace(",", ""))


def find(entry: dict, figures: list[dict]) -> dict | None:
    """The figure of the report that the key means: same place, and the same text, digits or cell."""
    here = [one for one in figures if plain(one["place"]) == plain(entry["place"])]
    text = plain(entry["text"])
    for fits in (
        lambda one: plain(one["printed"]) == text,
        lambda one: text in plain(one["printed"]) or plain(one["printed"]) in text,
        lambda one: digits(text) and digits(one["printed"]) == digits(text),
        lambda one: digits(text) and digits(text)[0] in digits(one["printed"]),
    ):
        if found := [one for one in here if fits(one)]:
            return found[0]
    cell = "cell " in entry["place"].lower() or "row " in entry["place"].lower()
    return here[0] if cell and len(here) == 1 else None


def corrected(entry: dict, figure: dict) -> bool:
    """Whether the correction holds the key's value, as finely as the key gives it. The sign isn't compared."""
    want = str(entry["right_value"])
    step = 10 ** -len(want.partition(".")[2])
    return any(
        abs(float(d) - abs(float(want))) <= step / 2 + 1e-9 for d in digits(figure["correction"] or "")
    )


def score(run: Path) -> tuple[Counter, list[str]]:
    counts, notes = Counter(), []
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(run.glob("*/report.json"))]
    figures = {report["draft"]["name"]: report["figures"] for report in reports}
    if missing := {"credit-note.docx", "credit-comparison.xlsx"} - set(figures):
        raise SystemExit(f"no finished check of {', '.join(sorted(missing))} in {run}")
    for entry in json.loads((HERE / "key.json").read_text(encoding="utf-8"))["items"]:
        found = find(entry, figures.get(entry["file"], []))
        want = entry["verdict"] if entry["verdict"] in ("right", "wrong") else "open"
        got = GROUPS.get(found["status"], "open") if found else "not listed"
        counts[want, got] += 1
        counts["settled by code"] += bool(found) and found["status"] in ("right", "wrong")
        if want == "wrong" == got:
            counts["corrected"] += corrected(entry, found)
        if want != got or (want == "wrong" and not corrected(entry, found)):
            shown = f"{found['status']}, {found['correction']}" if found else got
            notes.append(
                f"{entry['id']} {entry['file']}, {entry['place']}, {entry['text']!r}: {want}, got {shown}"
            )
    return counts, notes


def main() -> int:
    counts, notes = score(Path(sys.argv[1]))
    for want, name in (
        ("wrong", "Wrong figures"),
        ("right", "Right figures"),
        ("open", "Figures no filing settles"),
    ):
        row = {got: counts[want, got] for got in ("wrong", "right", "open", "not listed")}
        print(
            f"{name}: {sum(row.values())}, of them " + ", ".join(f"{n} {got}" for got, n in row.items() if n)
        )
    print(f"Corrections that hold the right value: {counts['corrected']} of {counts['wrong', 'wrong']}")
    settled = sum(n for key, n in counts.items() if isinstance(key, tuple) and key[1] in ("right", "wrong"))
    print(f"Settled by a sum that the program did again: {counts['settled by code']} of {settled}")
    print("\n".join(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
