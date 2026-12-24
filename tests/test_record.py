"""A record of proofs can be confirmed without a model, and a change to it is noticed."""

import json
import subprocess
import sys

import pytest

from veriledger.draft import check_record, prove, record
from veriledger.draft.locate import Source
from veriledger.draft.read import read

FILING = "In millions | 2025 | 2024\nRevenue | 812 | 790\nNet income | 101 | 95\n"
ROW = "Revenue | 812 | 790"


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "d.md").write_text(
        "# Orion\n\nIn 2025 revenue was $812 million, after $795 million a year before.\n"
    )
    draft = read(tmp_path / "d.md")
    figures = [one for one in prove.candidates(draft) if "$" in one.printed]
    sources, answers = {"Orion 10-K 2025.txt": Source("Orion 10-K 2025.txt", FILING)}, []
    for figure, verdict, value in zip(figures, ("right", "wrong"), ("812", "790"), strict=True):
        number = {"name": "a", "value": value, "quote": ROW, "file": "Orion 10-K 2025.txt", "year": None}
        answers.append(prove.Answer(figure, verdict, [number], "a"))
        prove.prove(answers[-1], sources)
    assert [one.level for one in answers] == ["checked", "checked"]
    around = {one.id: {"sentence": draft.blocks[one.block].text, "labels": ""} for one in figures}
    record.write(tmp_path / "r", draft, answers, around, {"Orion 10-K 2025.txt": FILING})
    return tmp_path


def reseal(folder, change):
    """What a careful forger does: changes a record and writes every hash anew."""
    path = folder / "r" / "record.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    change(lines)
    chain, out = record.digest(json.dumps(dict(sorted(lines[0]["filings"].items())))), []
    for line in lines:
        line["before"] = chain
        out.append(json.dumps(line, ensure_ascii=False, sort_keys=True))
        chain = record.digest(out[-1])
    path.write_text("\n".join(out) + "\n")
    (folder / "r" / "seal.txt").write_text(chain)


def test_a_fresh_record_holds_and_the_checker_runs_on_its_own(folder):
    done = subprocess.run(
        [sys.executable, "-I", str(folder / "r/check_record.py"), str(folder / "r"), "--draft", str(folder / "d.md")],
        capture_output=True, text=True, timeout=20, cwd="/",
    )  # fmt: skip
    assert done.returncode == 0 and "Everything in this record holds" in done.stdout, (
        done.stdout + done.stderr
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda x: x[1].update(verdict="wrong"),
        lambda x: x[2].update(verdict="right"),
        lambda x: x[1]["numbers"][0].update(value="813"),
        lambda x: x[1]["numbers"][0].update(quote="Revenue | 813 | 790"),
        lambda x: x[1]["numbers"][0].update(line=3),
        lambda x: x[1].update(value="813"),
        lambda x: x[2].update(printed="$796 million", value="796"),
        lambda x: x[2].update(correction="791"),
        lambda x: x[1].update(sum="a+1"),
        lambda x: x[1]["around"].update(sentence="Borealis earned nothing."),
    ],
)
def test_a_forged_record_is_noticed_even_with_new_hashes(folder, change):
    reseal(folder, change)
    assert check_record.check(folder / "r")[0]


def test_what_only_the_seal_can_show(folder):
    seal = (folder / "r" / "seal.txt").read_text().strip()
    reseal(folder, lambda x: x[1].update(why="another reason"))
    assert not check_record.check(folder / "r")[0]
    assert check_record.check(folder / "r", seal)[0] == ["the seal doesn't fit this record"]


def test_a_changed_filing_and_a_changed_draft_are_noticed(folder):
    path = folder / "r/filings/Orion 10-K 2025.txt"
    path.write_text(FILING.replace("812", "821"))
    assert any("was changed" in one for one in check_record.check(folder / "r")[0])
    path.write_text(FILING)
    (folder / "d.md").write_text("other")
    assert check_record.check(folder / "r", draft=folder / "d.md")[0] == [
        "this is not the draft that was checked"
    ]
