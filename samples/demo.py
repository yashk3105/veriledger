"""Writes docs/sample.js for the live page: the sample draft and the proofs of its finished check. No model.

python -m samples.demo
"""

import json
import re
from pathlib import Path

from veriledger.draft.read import read

ROOT = Path(__file__).resolve().parents[1]
_NUMBER = r"\d[\d,]*(?:\.\d+)?"


def plain(cell: str) -> str:
    return re.sub(r"[^\d.]", "", cell)


def figure(one: dict) -> dict:
    """The figure split into what is around the number and the number, its sum, and the rows that the sum uses."""
    before, number, after = re.fullmatch(rf"(\D*)({_NUMBER})(.*)", one["printed"]).groups()
    rows = []
    for source in one["sources"]:
        table = source["tables"][0]
        row = table["rows"][0]
        rows.append(
            dict(
                label=row["label"],
                heads=table["heads"],
                corner=table["corner"],
                cells=row["cells"],
                used=row["used"],
                filing=source["filing"],
                section=source["section"],
                url=source["url"],
            )
        )
    total = one["sum"] and one["sum"].rpartition(" = ")[0]
    # Where each number of the sum comes from: [row, column], or null for a plain factor such as 1000.
    parts, left = [], {(r, c) for r, row in enumerate(rows) for c in row["used"]}
    for match in re.finditer(_NUMBER, total or ""):
        place = next((p for p in sorted(left) if plain(rows[p[0]]["cells"][p[1]]) == plain(match[0])), None)
        left.discard(place)
        parts.append(place)
    assert not left, (one["printed"], left)
    return dict(id=one["id"], before=before, number=number, after=after, status=one["status"], sum=total,
                parts=parts, rows=rows, says=one["model_says"])  # fmt: skip


def sample() -> dict:
    report = json.loads((ROOT / "samples/reports/results-summary.json").read_text(encoding="utf-8"))
    blocks, waiting = [], list(report["figures"])
    for block in read(ROOT / "samples/results-summary.docx").blocks:
        kind = "head" if block.place.startswith("Heading") else "cell" if block.cell else "text"
        pieces, rest = [], block.text
        while waiting and waiting[0]["place"] == block.place:
            one = waiting.pop(0)
            before, _, rest = rest.partition(one["printed"])
            pieces += [before, one["id"]]
        blocks.append(
            dict(kind=kind, place=block.place, pieces=[piece for piece in [*pieces, rest] if piece])
        )
    assert not waiting
    return dict(model=report["model"], blocks=blocks, figures=[figure(one) for one in report["figures"]])


def script() -> str:
    body = json.dumps(sample(), ensure_ascii=False, indent=1)
    return f"// Written by samples/demo.py from the finished check in samples/reports. Don't edit.\nexport default {body};\n"


if __name__ == "__main__":
    (ROOT / "docs/sample.js").write_text(script(), encoding="utf-8")
    page = (ROOT / "samples/reports/results-summary.html").read_text(encoding="utf-8")
    (ROOT / "docs/report.html").write_text(page, encoding="utf-8")
