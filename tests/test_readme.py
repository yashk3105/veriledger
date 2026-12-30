"""The README, its guides and the samples: what they show is what the program wrote, and the key agrees."""

import json
import re
from pathlib import Path

import pytest

from evals import score

ROOT = Path(__file__).resolve().parents[1]
PAGES = {name: (ROOT / name).read_text(encoding="utf-8")
         for name in ("README.md", "docs/USING.md", "docs/HOW-IT-WORKS.md", "docs/EVIDENCE.md")}  # fmt: skip
README, USING, EVIDENCE = PAGES["README.md"], PAGES["docs/USING.md"], PAGES["docs/EVIDENCE.md"]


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
    rows = re.findall(r"^\| (.+?) \| (.+?) \| .+ \|$", USING.partition("## A proof")[0], re.M)[2:]
    assert len(rows) == len(shown) == 4
    for (said, given), (printed, correction) in zip(rows, shown, strict=True):
        assert said.count(printed) == 1 and given == correction
    assert f"4 of {len(figures)} figures are wrong, 1 needs a person" in USING


def test_links_and_wording():
    assert README.count("This is my personal project.") == 1
    for name, page in PAGES.items():
        assert "\u2014" not in page and "/Users/" not in page and "@@" not in page, name
        targets = re.findall(r"\]\(([^)#]+)[^)]*\)", page) + re.findall(
            r'(?:src|srcset|href)="([^"#]+)', page
        )
        for target in targets:
            assert target.startswith("https://") or ((ROOT / name).parent / target).exists(), (name, target)
    folders = re.findall(r"^\| `([\w/]+)` \|", README, re.M)
    assert folders
    for folder in folders:
        assert (ROOT / folder).is_dir(), folder


def test_the_readme_and_the_live_page_give_the_numbers_of_the_test():
    counts, _ = score.score(ROOT / "evals/results/claude-sonnet-5-6")
    of = {group: sum(n for key, n in counts.items() if isinstance(key, tuple) and key[0] == group)
          for group in ("right", "wrong", "open")}  # fmt: skip
    total, caught, passed = sum(of.values()), counts["wrong", "wrong"], counts["wrong", "right"]
    assert (caught, passed) == (of["wrong"], 0)
    assert (
        f"hold {total} figures. All {caught} wrong ones were caught, and none was passed as right" in README
    )
    live = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    assert (
        f"hold {total} figures: {of['right']} right, {of['wrong']} wrong on purpose, {of['open']} that"
        in live
    )
    assert f"caught all {caught} and passed none as right" in live
    assert (
        f"<dd>{total}</dd>" in live and f"<dd>{caught} of {of['wrong']}</dd>" in live and "<dd>0</dd>" in live
    )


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
    "model, name",
    [("claude-sonnet-5-6", "the stronger AI reviewer"), ("claude-haiku-5-5", "the cheaper AI reviewer")],
)
def test_the_published_numbers_come_from_the_saved_checks(model, name):
    counts, _ = score.score(ROOT / "evals/results" / model)
    good = sum(counts[group, group] for group in ("right", "wrong", "open"))
    assert f"| VeriLedger with {name} | {good} | {counts['wrong', 'right']} |" in EVIDENCE
    if "sonnet" in model:
        settled = sum(
            n for key, n in counts.items() if isinstance(key, tuple) and key[1] in ("right", "wrong")
        )
        assert f"{counts['settled by code']} of {settled} settled answers" in EVIDENCE
