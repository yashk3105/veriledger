"""The live page: its data is the finished check, and the browser compares exactly as the program does."""

import json
import random
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from samples import demo
from veriledger import mathcheck
from veriledger.draft import prove
from veriledger.draft.figures import Figure

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
RUN = """
import sample from "%s/sample.js"; import { check, summary, tries } from "%s/check.js"; import fs from "node:fs";
const by = Object.fromEntries(sample.figures.map((f) => [f.id, f]));
const typed = JSON.parse(fs.readFileSync(0)).map(([id, text]) => {
  const a = check(by[id], text);
  return [a.status, a.correction ?? null, a.slip?.text ?? null];
});
const first = sample.figures.map((f) => check(f, f.number));
const seen = first.map((a) => [a.status, a.correction ?? null]);
console.log(JSON.stringify({ typed, first: seen, summary: summary(first).text, tries:
  Object.fromEntries(sample.figures.map((f) => [f.id, tries(f)])) }));
"""


def browser(typed: list) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    code = RUN.replace("%s", DOCS.as_uri())
    done = subprocess.run([node, "--input-type=module", "-e", code], input=json.dumps(typed), text=True,
                          capture_output=True, timeout=60, check=True)  # fmt: skip
    return json.loads(done.stdout)


def by_the_program(figure: dict, text: str) -> tuple[str, str]:
    number = text.replace(",", "")
    printed = Figure(
        1, 0, 0, len(text), "", text, value=Decimal(number), decimals=len(number.partition(".")[2])
    )
    total = figure["sum"].replace(",", "")
    result = Decimal(str(mathcheck.verify(total, {}, Decimal(0), Decimal(0), Decimal(0)).computed))
    right = prove.Answer(printed, prove.RIGHT, calc=total, result=result)
    wrong = prove.Answer(printed, prove.WRONG, calc=total, result=result)
    prove._compare(right, {}, "")
    prove._compare(wrong, {}, "")
    return "wrong" if right.faults else "right", figure["before"] + wrong.correction + figure["after"]


def test_the_page_shows_the_finished_check():
    assert (DOCS / "sample.js").read_text(encoding="utf-8") == demo.script(), "run python -m samples.demo"
    assert (DOCS / "report.html").read_bytes() == (ROOT / "samples/reports/results-summary.html").read_bytes()
    report = json.loads((ROOT / "samples/reports/results-summary.json").read_text(encoding="utf-8"))
    seen = browser([])
    assert seen["summary"] == report["answer"]
    for (status, correction), figure in zip(seen["first"], report["figures"], strict=True):
        assert status == figure["status"]
        assert status != "wrong" or correction == figure["correction"]


def test_the_browser_compares_as_the_program_does():
    rnd, typed = random.Random(7), []
    figures = {one["id"]: one for one in demo.sample()["figures"] if one["sum"]}
    for figure in figures.values():
        exact = by_the_program(figure, "0.000001")[1]
        size = Decimal(demo.plain(exact))
        for _ in range(300):
            decimals = rnd.randint(0, 5)
            near = size + Decimal(rnd.randint(-12, 12)) / Decimal(10) ** rnd.randint(0, 5)
            near = near * rnd.choice([1, 1, 1, 1, 10, Decimal("0.1"), Decimal("0.5")])
            typed.append((figure["id"], f"{abs(near):{rnd.choice([',', ''])}.{decimals}f}"))
    seen = browser(typed)["typed"]
    for (id_, text), (status, correction, _) in zip(typed, seen, strict=True):
        assert (status, correction) == by_the_program(figures[id_], text), (id_, text)
    assert {status for status, *_ in seen} == {"right", "wrong"}


def test_a_figure_that_no_filing_settles_stays_with_a_person():
    seen = browser([[6, "150"], [6, "1"], [6, "abc"], [1, ""], [1, "1,2"], [1, "17.8.1"]])["typed"]
    assert [one[0] for one in seen] == ["needs a person"] * 2 + ["empty"] * 4


def test_the_page_names_the_mistake():
    typed = [[3, "128.5"], [7, "240"], [8, "27.5"], [10, "19,565"], [2, "331.9"], [2, "332"]]
    said = [one[2] for one in browser(typed)["typed"]]
    assert said == ["That is the figure for 2025: the wrong column.", "Too small by a factor of 10.",
                    "That is the column “As Reported (GAAP)”.", "Two digits are swapped.", None, None]  # fmt: skip


def test_every_offered_mistake_is_caught():
    """Only rounding to a whole number and the filing's own figure are right."""
    offers = [(int(id_), one) for id_, found in browser([])["tries"].items() for one in found]
    seen = browser([[id_, one["number"]] for id_, one in offers])["typed"]
    fine = ("The filing's figure", "Round it to a whole number")
    for (id_, one), (status, *_) in zip(offers, seen, strict=True):
        assert status == ("right" if one["name"] in fine else "wrong"), (id_, one)
