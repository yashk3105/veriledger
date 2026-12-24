"""The README and the samples: what they show is what the program wrote, and the key agrees."""

import json
import re
from pathlib import Path

import pytest

from evals import score

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def report(name: str) -> dict:
    return json.loads((ROOT / f"samples/reports/{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["results-summary.docx", "peer-sheet.xlsx"])
def test_the_sample_pages_agree_with_the_key(name):
    key = json.loads((ROOT / "samples/key.json").read_text(encoding="utf-8"))["drafts"][name]
    figures = report(name.partition(".")[0])["figures"]
    for entry, figure in zip(key, figures, strict=True):
        want = "needs a person" if entry["status"] == "not checked" else entry["status"]
        assert (figure["printed"], figure["status"]) == (entry["figure"], want)
        assert want != "wrong" or figure["correction"] == entry["correction"]


def test_the_example_is_the_sample():
    figures = report("results-summary")["figures"]
    shown = [(one["printed"], one["correction"]) for one in figures if one["status"] == "wrong"]
    rows = re.findall(r"^\| (.+?) \| (.+?) \| .+ \|$", README.partition("## A proof")[0], re.M)[2:]
    assert len(rows) == len(shown) == 4
    for (said, given), (printed, correction) in zip(rows, shown, strict=True):
        assert said.count(printed) == 1 and given == correction
    assert f"4 of {len(figures)} figures are wrong, 1 needs a person" in README


def test_links_and_wording():
    assert README.count("This is my personal project.") == 1
    assert "\u2014" not in README and "/Users/" not in README and "@@" not in README
    for target in re.findall(r"\]\(([^)#]+)[^)]*\)", README):
        assert target.startswith("https://") or (ROOT / target).exists(), target
    for folder in re.findall(r"^\| `([\w/]+)` \|", README, re.M):
        assert (ROOT / folder).is_dir(), folder


def test_the_score_counts_what_is_missing_and_what_is_wrong(tmp_path):
    with pytest.raises(SystemExit, match="credit-note"):
        score.score(tmp_path)
    for name in ("credit-note.docx", "credit-comparison.xlsx"):  # checked, but nothing was found
        (tmp_path / name).mkdir()
        (tmp_path / name / "report.json").write_text(json.dumps({"draft": {"name": name}, "figures": []}))
    counts, notes = score.score(tmp_path)
    assert counts["wrong", "not listed"] == 41 and counts["right", "not listed"] == 114 and len(notes) == 173
    entry = dict(place="Paragraph 1", text="$4.10bn", right_value=4.1)
    figures = [dict(place="Paragraph 1", printed="$4.1bn", correction="$4.2 billion")]
    assert score.find(entry, figures) is None  # other digits
    assert score.find(entry | {"text": "$4.1bn"}, figures) and not score.corrected(entry, figures[0])


@pytest.mark.parametrize(
    "model, name", [("claude-sonnet-5-6", "Claude Sonnet 5.6"), ("claude-haiku-5-5", "Claude Haiku 5.5")]
)
def test_the_published_numbers_come_from_the_saved_checks(model, name):
    counts, _ = score.score(ROOT / "evals/results" / model)
    good = sum(counts[group, group] for group in ("right", "wrong", "open"))
    assert f"| VeriLedger with {name} | {good} | {counts['wrong', 'right']} |" in README
    if "sonnet" in model:
        settled = sum(
            n for key, n in counts.items() if isinstance(key, tuple) and key[1] in ("right", "wrong")
        )
        assert f"{counts['settled by code']} of {settled} settled answers" in README
