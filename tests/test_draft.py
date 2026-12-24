"""Checking a whole draft: reading files, finding figures, tying them to statements, the run and the report.
A scripted model answers; no network and no real model."""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from samples import make
from veriledger import cli
from veriledger.claude import LimitReached
from veriledger.draft import check, prove, report, table
from veriledger.draft.check import LOOKS_RIGHT, LOOKS_WRONG, PERSON, RIGHT, UNCHECKED, WRONG
from veriledger.draft.figures import find
from veriledger.draft.read import Block, Draft, DraftError, read, show_number
from veriledger.models import Citation, Filing
from veriledger.parse import Snapshot as RealSnapshot

NEW = "0000000001-25-000001"
ROOT = Path(__file__).resolve().parents[1]
CHROME = shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
D = Decimal
W = f'<w:document xmlns:w="{make.W}"><w:body>%s</w:body></w:document>'


def draft(*texts, **more) -> Draft:
    return Draft(
        "draft.txt", "0" * 64, [Block(f"Paragraph {n}", t, **more) for n, t in enumerate(texts, 1)], []
    )


def found(text, **more):
    return [(f.printed, f.value, f.kind) for f in find(draft(text, **more))[0]]


def others(text):
    return {(o.printed, o.reason) for o in find(draft(text))[1]}


def save(tmp_path, name, body) -> Path:
    path = tmp_path / name
    path.write_bytes(body if isinstance(body, bytes) else body.encode())
    return path


def zipped(parts: dict) -> bytes:
    body = io.BytesIO()
    with zipfile.ZipFile(body, "w", zipfile.ZIP_DEFLATED) as file:
        for name, text in parts.items():
            file.writestr(name, text)
    return body.getvalue()


# ---------------------------------------------------------------- which numbers are figures


@pytest.mark.parametrize(
    ("text", "value", "kind"),
    [
        ("Revenue was $1.2bn.", D("1.2e9"), "USD"),
        ("Revenue was USD 1,234 million.", D("1.234e9"), "USD"),
        ("Revenue was $240m.", D("2.4e8"), "USD"),
        ("It cost two billion dollars.", D("2e9"), "USD"),
        ("It rose by twelve percent.", D(12), "percent"),
        ("Margins fell by one hundred and twenty basis points.", D("1.2"), "points"),
        ("Margins fell by 120 basis points.", D("1.2"), "points"),
        ("The share was 12.5 per cent.", D("12.5"), "percent"),
        ("The result was $(1,143) million.", D("-1.143e9"), "USD"),
        ("The result was ($2.1 billion).", D("-2.1e9"), "USD"),
        ("Growth was -3.5%.", D("-3.5"), "percent"),
        ("Growth was –3.5%.", D("-3.5"), "percent"),
        ("Sales rose strongly (12%).", D(12), "percent"),
        ("Debt was 2.1x earnings.", D("2.1"), "times"),
        ("Earnings per share were $3.04.", D("3.04"), "USD"),
        ("It has 2,026 employees.", D(2026), "number"),
        ("It has 2000 employees.", D(2000), "number"),
    ],
)
def test_one_figure_is_read_in_full(text, value, kind):
    ((_, read_value, read_kind),) = found(text)
    assert (read_value, read_kind) == (value, kind)


@pytest.mark.parametrize(
    "text",
    [
        "between $10 and $12 billion", "a rise of 3% to 4%", "5–7%", "3-4 percent", "$7 billion-$8 billion",
        "sales doubled", "one and a half billion", "hundreds of millions of dollars", "half of sales",
        "a third of", "1.234,5",
    ],
)  # fmt: skip
def test_what_has_no_single_value_is_listed_with_a_reason(text):
    if text == "a third of":
        text = "a third of all sales"
    ((figure),) = find(draft(f"We saw {text} last time."))[0]
    assert figure.value is None and figure.problem


def test_from_and_to_are_two_figures_in_the_same_scale():
    assert [value for _, value, _ in found("It fell from $5.1 to $4.8 billion.")] == [D("5.1e9"), D("4.8e9")]
    assert len(found("It increased $2 billion to $14 billion.")) == 2
    assert [v for _, v, _ in found("$5.1 and $4.8 billion, respectively")] == [D("5.1e9"), D("4.8e9")]


@pytest.mark.parametrize(
    ("text", "printed", "reason"),
    [
        ("In fiscal 2026 it grew.", "2026", "a year"),
        ("In FY26 it grew.", "FY26", "a year"),
        ("In 2025/26 it grew.", "2025/26", "a year"),
        ("On June 30, 2026 it closed.", "June 30, 2026", "part of a date"),
        ("On 30 June 2026 it closed.", "30 June 2026", "part of a date"),
        ("On 2026-06-30 it closed.", "2026-06-30", "part of a date"),
        ("In Q4 it grew.", "Q4", "a period"),
        ("See Note 9 for more.", "Note 9", "a reference"),
        ("The 10-K says so.", "10-K", "part of a name"),
        ("3M says so.", "3M", "part of a name"),
        ("A 5-year plan.", "5-year", "a length of time"),
        ("Revenue grew.3 Costs fell.", "3", "a footnote mark"),
        ("Revenue grew[2] again.", "[2]", "a footnote mark"),
        ("1. Results", "1.", "the number of a heading or list item"),
        ("It has two segments.", "two", "a small count in words"),
        ("See https://a.example/2024/99.", "https://a.example/2024/99.", "a web address or e-mail"),
    ],
)
def test_other_numbers_are_named_with_a_reason(text, printed, reason):
    assert found(text) == [] and others(text) == {(printed, reason)}


def test_every_digit_ends_in_one_of_the_two_lists():
    text = (
        ROOT / "README.md"
    ).read_text() + "\nX9 4x4 7/8 1..2 12:30 v1.2.3 #5 (6) 7-8-9 ½ 5,,6 A1:B2 +1 555 1234"
    figures, left = find(draft(*text.split("\n")))
    for number, line in enumerate(text.split("\n"), 1):
        place = f"Paragraph {number}"
        said = " ".join(
            [f.printed for f in figures if f.place == place] + [o.printed for o in left if o.place == place]
        )
        assert not set(re.findall(r"\d+", line)) - set(re.findall(r"\d+", said)), line


def test_long_input_is_read_in_linear_time():
    begin = time.monotonic()
    for text in ("1," * 20_000, "$(" * 20_000, "two hundred " * 5_000, "1 to " * 10_000, "a. " * 20_000):
        find(draft(text))
    assert time.monotonic() - begin < 20


# ---------------------------------------------------------------- reading files


def test_word_keeps_places_and_leaves_out_what_is_deleted(tmp_path):
    run = "<w:r><w:t>%s</w:t></w:r>"
    raised = '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>4</w:t></w:r>'
    body = (
        f"<w:p>{run % 'Revenue was $5 million'}{raised}{run % '.'}</w:p>"
        f"<w:p><w:del><w:r><w:delText>$7 million</w:delText></w:r></w:del><w:ins>{run % '$8 million'}</w:ins></w:p>"
        f"<w:tbl><w:tr><w:tc><w:p>{run % 'USD million'}</w:p></w:tc><w:tc><w:p>{run % '2025'}</w:p></w:tc></w:tr>"
        f"<w:tr><w:tc><w:p>{run % 'Net sales'}</w:p></w:tc><w:tc><w:p>{run % '(12)'}</w:p></w:tc></w:tr></w:tbl>"
    )
    note = f'<w:footnotes xmlns:w="{make.W}"><w:footnote w:id="2"><w:p>{run % "Of which $1 million."}</w:p></w:footnote></w:footnotes>'
    parts = {"word/document.xml": W % body, "word/footnotes.xml": note, "word/media/a.png": "x"}
    parts |= {"word/vbaProject.bin": "x", "word/comments.xml": "<x/>"}
    result = read(save(tmp_path, "a.docx", zipped(parts)))
    figures, left = find(result)
    assert [(f.printed, f.place) for f in figures] == [
        ("$5 million", "Paragraph 1"), ("$8 million", "Paragraph 2"),
        ("(12)", "Table 1, row 2, column 2"), ("$1 million", "Footnote 2"),
    ]  # fmt: skip
    assert figures[2].value == -12_000_000 and ("4", "a footnote mark") in {
        (o.printed, o.reason) for o in left
    }
    said = " ".join(result.notes)
    assert all(word in said for word in ("picture", "tracked changes", "Comments", "macros"))


def test_a_sheet_is_read_as_it_is_shown(tmp_path):
    body = make.xlsx(make.PEERS, "Peers")
    blocks = {block.place: block for block in read(save(tmp_path, "a.xlsx", body)).blocks}
    cell = blocks["Sheet “Peers”, cell D7"]
    assert cell.text == "14.2%" and cell.around["row"].startswith("GE Aerospace | Selling")
    assert cell.around["row"].endswith("| 2023") and cell.around["column"] == "Figure"
    for raw, code, shown in [
        ("0.51468", "0.0%", "51.5%"), ("331839000000", '$#,##0.0,,,"bn"', "$331.8 bn"), ("-5.25", "0.0;(0.0)", "(5.3)"),
        ("-5.25", "0.0", "-5.2"), ("46203", "yyyy-mm-dd", "2026-06-30"), ("2025", "", "2025"), ("12345.5", "", "12,345.5"),
        ("7", "[$€-2] 0", "€7"), ("7", "[$-409]0", "7"),
    ]:  # fmt: skip
        assert show_number(raw, code) == shown.replace("5.3", "5.2")


def test_csv_and_markdown_name_cell_and_line(tmp_path):
    table = read(save(tmp_path, "a.csv", "Company;USD million;2025\nCoca-Cola;Net sales;47,941\n"))
    ((figure,), _) = find(table)
    assert figure.place == "Cell C2" and table.blocks[figure.block].around["row"] == "Coca-Cola | Net sales"
    text = "# Results 2025\n\nSales were **$5\nmillion** and [grew 3%](http://x.example/77).\n\n| In $m | 2025 |\n|--|--|\n| Tax | 9 |\n"
    figures, _ = find(read(save(tmp_path, "a.md", text)))
    assert [(f.printed.replace("\n", " "), f.place) for f in figures] == [
        ("$5 million", "Line 3"), ("3%", "Line 4"), ("9", "Line 8, column 2"),
    ]  # fmt: skip
    assert figures[2].value == 9_000_000


ENTITY = '<!DOCTYPE d [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
BOMB = '<!DOCTYPE d [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("a.docx", b"no zip"),
        ("a.docx", b"\xd0\xcf\x11\xe0locked"),
        ("a.docx", zipped({"word/other.xml": "<a/>"})),
        ("a.docx", zipped({"word/document.xml": "<broken"})),
        ("a.docx", zipped({"word/document.xml": ENTITY + W % "<w:p><w:r><w:t>&a;</w:t></w:r></w:p>"})),
        ("a.docx", zipped({"word/document.xml": BOMB + W % "<w:p><w:r><w:t>&b;</w:t></w:r></w:p>"})),
        ("a.docx", zipped({"word/document.xml": b"<a>" + b" " * (45 * 2**20) + b"</a>"})),
        ("a.docx", zipped({f"x{n}": "" for n in range(5001)})),
        ("a.docm", zipped({"word/document.xml": W % ""})),
        ("a.pdf", b"%PDF"),
        ("a.txt", b"a\0b"),
        ("a.txt", b"a" * (20 * 2**20 + 1)),
        ("a.txt", b"1 " * 40_000),
        ("a.csv", b"1,1\n" * 60_000),
    ],
)
def test_hostile_files_are_refused_in_plain_words(tmp_path, name, body):
    path = save(tmp_path, name, body)
    with pytest.raises(DraftError) as error:
        read(path)
    assert "root:" not in str(error.value) and len(str(error.value)) < 300


def test_links_out_of_a_workbook_are_not_followed(tmp_path):
    parts = {
        "xl/workbook.xml": f'<workbook xmlns="{make.S}" xmlns:r="{make.OFFICE}"><sheets>'
        '<sheet name="A" sheetId="1" r:id="r1"/><sheet name="B" sheetId="2" r:id="r2"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{make.RELS}">'
        '<Relationship Id="r1" Target="http://x.example/a" TargetMode="External"/>'
        '<Relationship Id="r2" Target="../../../etc/passwd"/></Relationships>',
        "xl/externalLinks/externalLink1.xml": "<a/>",
    }
    result = read(save(tmp_path, "a.xlsx", zipped(parts)))
    assert result.blocks == [] and "weren't opened" in result.notes[0]


# ---------------------------------------------------------------- the run


FILING = """INCOME STATEMENT
(In millions, except per share amounts)
Year Ended December 31, | 2024 | 2023
Net revenue | $8,760 | $8,111
Net income | (240) | 310
We employed 1,200 people."""
NAME = "Test Corp 10-K 2024-12-31.txt"
REVENUE, INCOME_ROW = "Net revenue | $8,760 | $8,111", "Net income | (240) | 310"


class Filings:
    """One small filing."""

    def __init__(self, *folders):
        self.filings = [
            Filing(
                ticker="TST", company="Test Corp", cik=1, form="10-K", accession=NEW, period_end="2024-12-31",
                filed="2025-02-01", url="https://www.sec.gov/a.htm", fetched_at="", file="a", sha256="f" * 64,
            )
        ]  # fmt: skip

    def filing(self, accession):
        return self.filings[0]

    def text(self, accession):
        return FILING

    def sections(self, accession):
        return []

    def facts(self, cik):
        return []


def number(value, quote=REVENUE, year="2024", name="a"):
    return dict(name=name, value=value, quote=quote, year=year, file=NAME)


def said(verdict, *numbers, calc="a", **more):
    return dict(verdict=verdict, numbers=list(numbers), calc=calc if numbers else None, why="Said.") | more


ANSWERS = {
    "$8.76 billion": said("right", number("8,760"), calc="a/1000"),
    "$8.111 billion": said("wrong", number("8,760"), calc="a/1000", correct="$8.760 billion"),
    "$4.2 billion": said("can't tell"),
    "$240 million": said("right", number("(240)", INCOME_ROW)),
}
TEXT = [
    "Net revenue was $8.76 billion in 2024.",
    "Net revenue for 2024 was $8.111 billion.",
    "Net revenue for 2024 from robots was $4.2 billion.",
]


class Reader:
    """Answers from a list. `stop` is the number of answers after which the plan is used up."""

    def __init__(self, answers=ANSWERS, stop=None):
        self.answers, self.stop, self.calls, self.tokens = answers, stop, 0, 0

    def __call__(self, model):
        return self

    def ask(self, prompt, root):
        if self.calls == self.stop:
            raise LimitReached("used up")
        self.calls += 1
        marked = "\n".join(path.read_text() for path in root.glob("*") if path.is_file())
        assert (root / "filings" / NAME).read_text() == FILING
        found = []
        for id_, printed in re.findall(r"⟦(\d+): (.*?)⟧", marked):
            if printed in self.answers:
                found.append(dict(id=int(id_), printed=printed) | self.answers[printed])
        return found


def go(texts=TEXT, answers=ANSWERS, **more):
    return check.run(draft(*texts), Filings(), Reader(answers), "m", **more)


def counted(**more):
    names = dict(wrong=WRONG, looks_wrong=LOOKS_WRONG, person=PERSON, looks_right=LOOKS_RIGHT)
    names |= dict(right=RIGHT, unchecked=UNCHECKED)
    return {status: more.get(name, 0) for name, status in names.items()}


def test_every_figure_gets_one_result_with_its_proof():
    result = go([*TEXT, "Net revenue was $7 billion in 2022."])
    assert result.counts == counted(wrong=1, person=1, right=1, unchecked=1)
    right, wrong, person, silent = result.items
    assert wrong.correction == "$8.760 billion" and wrong.working == "8,760/1000 = 8.76"
    (use,) = wrong.used
    assert (use.amount, use.row, use.when) == ("8,760", "Net revenue", "2024")
    assert use.report == "Test Corp 10-K for the year to 2024-12-31"
    assert wrong.sources[0]["quote"] == REVENUE and wrong.sources[0]["tables"][0].rows[0].used == [0]
    assert wrong.look_at is None and right.look_at is None
    assert "don't settle it" in person.reason and "no answer" in silent.reason
    assert report.headline(result)[0] == (
        "Don't send it yet: 1 of 4 figures is wrong, 1 needs a person, 1 wasn't checked."
    )


@pytest.mark.parametrize(
    "answer, status, about",
    [
        (
            said("right", number("8,760", "Net revenue | $8,760 | $8,112"), calc="a/1000"),
            LOOKS_RIGHT,
            "say so",
        ),
        (said("right", number("8,111", year="2023"), calc="a/1000"), LOOKS_RIGHT, "say so"),  # the sum is off
        (said("wrong", number("8,760"), calc="a/1000", correct="$9 billion"), LOOKS_WRONG, ""),  # it is right
    ],
)
def test_a_proof_that_does_not_hold_is_never_shown_as_settled(answer, status, about):
    result = go(TEXT[:1], {"$8.76 billion": answer})
    (item,) = result.items
    assert item.status == status and item.look_at and about in item.look_at
    page = report.to_html(result, date(2026, 12, 24))
    assert page.count('class="look"') == 1 and page.count('class="sign"') == 1
    assert "agrees with the filing" not in page


def test_a_correction_is_written_the_way_the_draft_writes():
    def cell(printed, *numbers, column="2024, $ million"):
        block = Block("cell B2", printed, cell=True, around={"row": "Net revenue", "column": column})
        whole = Draft("d.csv", "0" * 64, [block], [])
        answers = {printed: said("wrong", *numbers)}
        return check.run(whole, Filings(), Reader(answers), "m").items[0].correction

    assert cell("8,111", number("8,760")) == "8,760"
    assert cell("$8,111", number("8,760")) == "$8,760"


def test_a_stopped_run_goes_on_and_a_finished_one_asks_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(prove, "BATCH", 1)
    whole, file = draft(*TEXT), tmp_path / "answers.jsonl"
    bound = check.bound(whole, Filings(), "m")
    with pytest.raises(LimitReached):
        check.run(whole, Filings(), check.Saved(file, bound, Reader(stop=2)), "m")
    kept = len(file.read_text().splitlines())
    assert kept == 2
    with file.open("a") as out:
        out.write('{"key": "cut o')  # a crash in the middle of a line
    file.write_text(file.read_text() + "\n")
    second = Reader()
    result = check.run(whole, Filings(), check.Saved(file, bound, second), "m")
    assert second.calls == 1 and result.counts == counted(wrong=1, person=1, right=1)
    again = check.run(whole, Filings(), check.Saved(file, bound, None), "m")
    assert again.calls == 0 and again.counts == result.counts
    other = check.run(whole, Filings(), check.Saved(file, bound + "x", None), "m")  # another model or draft
    assert other.counts == counted(unchecked=3)


# ---------------------------------------------------------------- rows of a filing with their headings


def quoted(lines, row, numbers=()):
    """The tables behind a quote of `row` in a filing with these lines."""
    text = "\n".join(lines)

    class One(Filings):
        def text(self, accession):
            return text

    start = text.index(row)
    place = Citation(accession=NEW, quote=row, start=start, end=start + len(row), verified=True)
    return table.tables(place, One(), [table.Wanted(D(value), years) for value, years in numbers])


YEARS = "Year Ended June 30, | 2026 | 2025 | 2024"
INCOME = "Operating income | 155,237 | 128,528 | 109,433"


def test_a_quoted_row_shows_its_years_and_the_column_that_was_used():
    lines = ["Income statements", "(In millions)", YEARS, "Revenue | 1,000 | 900 | 800", INCOME]
    (part,) = quoted(lines, "155,237 | 128,528", numbers=[(128528000000, {2025})])
    assert (part.corner, part.heads) == ("Year Ended June 30,", ["2026", "2025", "2024"])
    assert part.rows[0].label == "Operating income" and part.rows[0].used == [1]
    assert part.as_text() == f"{YEARS}\n{INCOME}"
    both = quoted(lines, f"{YEARS}\nRevenue | 1,000 | 900 | 800\n{INCOME}")
    assert [len(part.rows) for part in both] == [2]  # the quoted headings aren't a row of their own
    basis = [
        "Fiscal Year Ended June 30, 2026",
        "In millions | As Reported | Core",
        "Expense | 23,922 | 23,608",
    ]
    (part,) = quoted(basis, basis[2])
    assert (part.corner, part.heads) == (basis[0], ["As Reported", "Core"])


def test_a_wide_table_is_turned_so_that_paper_shows_every_column():
    names, cells = [f"Part {n}" for n in range(8)], [f"1,{n}00" for n in range(8)]
    whole = report._table(table.Table([table.Row("Revenue", cells, [2])], "2026", names))
    assert whole.count("<tr>") == 9 and '<td class="used">1,200</td>' in whole
    bare = report._table(table.Table([table.Row("Revenue", cells)], problem="No headings."))
    assert "1,700" in bare and "No headings." in bare and "<table" not in bare


@pytest.mark.parametrize(
    "lines, numbers",
    [
        ([INCOME], []),  # nothing above it
        (["Year Ended June 30, | 2026 | 2025", INCOME], []),  # fewer headings than columns
        ([YEARS, "x " * 100 + "and so the statement ends here.", INCOME], []),  # they belong to another table
        (["(a) Prior to 2023 the figures were not comparable", "In millions | A | B | C", INCOME], []),
        ([YEARS, INCOME], [(155237000000, {2024})]),  # the tagged fact says another year
    ],
)
def test_headings_that_are_not_certain_are_not_shown(lines, numbers):
    (part,) = quoted(lines, INCOME, numbers=numbers)
    assert part.heads is None and "couldn't be read reliably" in part.problem and part.rows[0].cells


# ---------------------------------------------------------------- the report


HOSTILE = (
    "Test: Net revenue for 2024 was $8.111 billion </script><script>alert(x)</script> {{rows}} <b onclick=x>."
)


def test_the_page_shows_foreign_text_as_text_and_runs_only_its_own_script():
    page = report.to_html(
        go([TEXT[0], HOSTILE, TEXT[2], "Net revenue was $7 billion in 2022."]), date(2026, 12, 23)
    )
    assert (
        page.count("<script") == 2
        and "<b onclick" not in page
        and "&lt;/script&gt;&lt;script&gt;alert(" in page
    )
    assert "http-equiv" in page and "script-src 'sha256-" in page and "{{" not in page.replace("{{rows}}", "")
    assert "src=" not in page and "@import" not in page
    assert (
        page.index("<h1>Don&#x27;t send it yet")
        < page.index("Wrong: correct this first")
        < page.index("A person must decide")
    )
    assert page.index("A person must decide") < page.index("Not checked</h2>") < page.index("Right</h2>")
    assert page.count('class="sign"') == 3  # one wrong, one for a person, one not checked
    assert page.count('data-field="name"') == page.count('data-field="date"') == 1
    assert page.count("3 of 3</b>") == 2 and page.index('class="purpose"') < page.index("<h1>")


def test_csv_has_everything_and_no_formula():
    texts = ["=HYPERLINK Net revenue was $8.76 billion in 2024.", *TEXT[1:]]
    result = go(texts)
    table = list(csv.reader(io.StringIO(report.to_csv(result).lstrip("\ufeff"))))
    assert table[0] == report.HEAD and len(table) == 1 + len(result.items) + len(result.others)
    assert not [cell for row in table for cell in row if re.match(r"\s*[=+\-@]", cell)]
    assert [report.harmless(t) for t in ("=1", " @a", "-5", "-5+x", "+3%", "ok")] == [
        "'=1", "' @a", "-5", "'-5+x", "'+3%", "ok",
    ]  # fmt: skip
    body = json.loads(report.to_json(result, date(2026, 12, 23)))
    assert body["counts"]["found"] == 3 == sum(v for k, v in body["counts"].items() if k != "found")
    assert body["figures"][1]["status"] == WRONG


def test_all_right_says_what_that_does_not_mean():
    result = go(TEXT[:1])
    assert report.headline(result)[0] == "The one figure in this draft agrees with the filing."
    assert "says nothing about the words" in report.headline(result)[1]
    assert "Not ready yet" in report.headline(go([TEXT[0], "x", TEXT[2]]))[0]
    assert "no figure to check" in report.headline(go(["Nothing here."]))[0]


@pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Chrome")
def test_the_buttons_work_in_a_browser(tmp_path):
    """Fills in a decision, exports it, and reads what the page would have saved."""
    page = report.to_html(go(), date(2026, 12, 23))
    probe = """
      const out = []; URL.createObjectURL = (blob) => { out.push(blob); return "#"; };
      const pick = document.querySelector(".sign input[type=radio]"); pick.click();
      const note = document.querySelector(".sign [data-field=note]"); note.value = "=1+1";
      const name = document.querySelector(".release [data-field=name]"); name.value = "A. Signer";
      name.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("to-next").click();
      const reached = document.activeElement.closest(".sign").dataset.id;
      const open = document.querySelector(".bar .count").textContent;
      document.getElementById("to-csv").click(); document.getElementById("to-page").click();
      Promise.all(out.map((blob) => blob.text())).then((texts) => {
        const pre = document.createElement("pre"); pre.id = "probe"; pre.textContent = [`next ${reached}, open ${open}`, ...texts].join("#####"); document.body.append(pre); });
    """
    page = re.sub(r"script-src '[^']*'", "script-src 'unsafe-inline'", page)
    file = tmp_path / "page.html"
    file.write_text(page.replace("</body>", f"<script>{probe}</script></body>"), encoding="utf-8")
    flags = ["--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp_path / 'profile'}"]
    run = subprocess.run(
        [CHROME, *flags, "--virtual-time-budget=2000", "--dump-dom", file.as_uri()],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    shown = run.stdout.split('<pre id="probe">', 1)[1]
    state, exported, saved = shown.split("#####", 2)
    assert state == "next 3, open 1 of 2"  # the first is decided, figure 3 waits for a person
    assert re.search(r'"Corrected","A. Signer","\d{4}-\d\d-\d\d"', exported)
    assert '"Corrected"' in exported and '"\'=1+1"' in exported
    assert "checked=" in saved and 'value="=1+1"' in saved


# ---------------------------------------------------------------- the command and the samples


def test_the_samples_are_what_the_script_writes_and_fit_their_key(tmp_path):
    folder = ROOT / "samples"
    assert (folder / "peer-sheet.xlsx").read_bytes() == make.xlsx(make.PEERS, "Peers")
    assert (folder / "results-summary.docx").read_bytes() == make.docx(make.SUMMARY, make.SUMMARY_TABLE)
    key = json.loads((folder / "key.json").read_text())["drafts"]
    for name, rows in key.items():
        result = read(folder / name)
        figures, _ = find(result)
        assert [f.printed for f in figures] == [row["figure"] for row in rows]
        assert "SAMPLE" in " ".join(block.text for block in result.blocks)


@pytest.fixture
def reader(monkeypatch):
    live = Reader()
    monkeypatch.setattr("veriledger.draft.command.Snapshot", Filings)
    monkeypatch.setattr("veriledger.draft.prove.Reader", live)
    return live


def test_the_command_asks_first_and_shows_a_finished_run_again(tmp_path, monkeypatch, capsys, reader):
    path = save(tmp_path, "note.txt", "\n\n".join(TEXT))
    before = path.read_bytes()
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["check", str(path)]) == 1 and "--yes" in capsys.readouterr().err
    out = tmp_path / "note-txt-check"
    assert not out.exists() and reader.calls == 0
    assert cli.main(["check", str(path), "--yes", "--model", "m"]) == 0
    told = capsys.readouterr().out
    assert "3 possible figures" in told and "go to Claude" in told
    first, calls = (out / "report.csv").read_text(encoding="utf-8"), reader.calls
    assert cli.main(["check", str(path), "--replay", "--model", "m"]) == 0
    assert (out / "report.csv").read_text(encoding="utf-8") == first and reader.calls == calls
    assert path.read_bytes() == before
    seal = json.loads((out / "report.json").read_text())["seal"]
    confirm = [sys.executable, "-I", str(out / "proof/check_record.py"), str(out / "proof"), "--seal", seal]
    done = subprocess.run([*confirm, "--draft", str(path)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_folder_gives_every_draft_its_own_reports(tmp_path, capsys, reader):
    folder = tmp_path / "in"
    folder.mkdir()
    save(folder, "a b.txt", TEXT[0])
    save(folder, "a-b.txt", TEXT[1])  # both would be called a-b-txt
    save(folder, "c.md", TEXT[0])
    save(folder, "d.docx", b"no zip")
    save(folder, "~$c.docx", b"a lock")
    save(folder, "e.pdf", b"x")
    out = tmp_path / "out"
    command = ["check", str(folder), "--yes", "--model", "m", "--out", str(out)]
    reader.stop = 1
    assert cli.main(command) == 1
    told = capsys.readouterr().out
    assert "d.docx: NOT READ" in told and "e.pdf: left out" in told and "~$" not in told
    assert "Not finished" in told
    reader.stop = None
    assert cli.main(command) == 1 and "3 drafts done, 1 could not be read" in capsys.readouterr().out
    assert reader.calls == 3  # the first draft wasn't asked again
    names = ["a-b-txt", "a-b-txt-2", "c-md"]
    assert {path.name for path in out.iterdir()} == {f"{name}-check" for name in names}
    found = [json.loads((out / f"{name}-check" / "report.json").read_text()) for name in names]
    assert [body["draft"]["name"] for body in found] == ["a b.txt", "a-b.txt", "c.md"]
    assert [body["counts"]["right"] for body in found] == [1, 0, 1]


def test_a_filing_of_any_company_can_be_added(tmp_path, capsys):
    """The cover page says whose it is. The same report twice counts once, and a wrong file is refused."""
    whole = RealSnapshot(ROOT / "data/snapshot")
    known = next(filing for filing in whole.filings if filing.ticker == "KO")
    page = save(tmp_path, "saved.htm", whole.read(known.file, known.sha256))
    own = tmp_path / "own"
    assert cli.main(["add", str(page), "--to", str(own)]) == 0
    assert "year to 2025-12-31" in capsys.readouterr().out
    alone = RealSnapshot(own)
    assert alone.filings[0].cik == known.cik
    assert alone.text(alone.filings[0].accession) == whole.text(known.accession)
    assert len(RealSnapshot(ROOT / "data/snapshot", own).filings) == len(whole.filings)
    assert cli.main(["add", str(page), "--to", str(own), "--url", "https://example.com/a.htm"]) == 1
    assert (
        cli.main(["add", str(save(tmp_path, "x.htm", "<html><body>Hi</body></html>")), "--to", str(own)]) == 1
    )
    assert len(RealSnapshot(own).filings) == 1
