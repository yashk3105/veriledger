"""Writes the proofs of a draft into a folder that anyone can check again later, without this package and without a model.

The folder holds record.jsonl (one line per figure, each bound to the line before it), the text of the filings that
were read, and check_record.py, a small program that needs nothing but Python.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from .prove import Answer, shown
from .read import Draft

CHECKER = Path(__file__).with_name("check_record.py")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def entry(answer: Answer, around: dict[str, str]) -> dict:
    """All that is needed to confirm one answer again."""
    figure, size = answer.figure, shown(answer.figure)
    return {
        "place": figure.place,
        "printed": figure.printed,
        "value": None if size is None else str(size),
        "decimals": figure.decimals,
        "around": around,
        "verdict": answer.verdict,
        "level": answer.level,
        "why": answer.why,
        "numbers": [
            {
                "name": one["name"],
                "value": str(one["value"]),
                "quote": one["quote"],
                "file": spot.file,
                "line": spot.line,
            }
            for one, spot in zip(answer.numbers, answer.spots, strict=False)
        ],
        "sum": answer.calc,
        "years": answer.years,
        "result": None if answer.result is None else str(answer.result),
        "correction": answer.correction,
        "notes": [*answer.faults, *answer.marks],
    }


def write(
    folder: Path,
    draft: Draft,
    answers: list[Answer],
    around: dict[int, dict[str, str]],
    filings: dict[str, str],
) -> str:
    """Returns the seal: the hash of the last line, which stands for the whole record."""
    (folder / "filings").mkdir(parents=True, exist_ok=True)
    for name, text in filings.items():
        (folder / "filings" / name).write_text(text, encoding="utf-8")
    seal = digest(json.dumps({name: digest(text) for name, text in sorted(filings.items())}))
    lines = [
        {
            "draft": draft.name,
            "draft_sha256": draft.sha256,
            "filings": {n: digest(t) for n, t in sorted(filings.items())},
        }
    ]
    lines += [entry(answer, around.get(answer.figure.id, {})) for answer in answers]
    with (folder / "record.jsonl").open("w", encoding="utf-8") as file:
        for line in lines:
            line["before"] = seal
            body = json.dumps(line, ensure_ascii=False, sort_keys=True)
            seal = digest(body)
            file.write(body + "\n")
    (folder / "seal.txt").write_text(seal + "\n")
    shutil.copyfile(CHECKER, folder / "check_record.py")
    return seal
