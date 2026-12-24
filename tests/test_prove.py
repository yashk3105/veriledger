"""Read first, prove afterwards: the proof and the choice between answers. No model, no network."""

from decimal import Decimal

import pytest

from veriledger.claude import objects
from veriledger.draft import prove
from veriledger.draft.figures import Figure
from veriledger.draft.locate import Source
from veriledger.draft.prove import NONE, OPEN, RIGHT, WRONG, Answer, cause, choose
from veriledger.draft.read import read

FILING = """CASH FLOWS
(In millions, except per share amounts)
Year Ended December 31, | 2025 | 2024 | 2023
Net cash from operations | $2,306 | $1,819 | $6,680
Capital spending | (910) | (1,181) | (1,615)
Diluted earnings per share | $8.98 | $7.46 | $6.08
Marmaxx
Segment profit margin | 15.1% | 14.1% | 13.7%
HomeGoods
Segment profit margin | 12.2% | 10.9% | 9.7%
Canada
Segment profit margin | 13.4% | 13.5% | 14.3%
We had $13.7 billion of commercial paper at year end.
"""
SOURCES = {"A 10-K 2025.txt": Source("A 10-K 2025.txt", FILING)}
OPERATIONS = "Net cash from operations | $2,306 | $1,819 | $6,680"


def figure(printed="2,306", value="2306000000", power=6, decimals=0, kind="USD"):
    value = None if value is None else Decimal(value)
    return Figure(1, 0, 0, len(printed), "Paragraph 1", printed, value, kind, power, decimals)


def number(value="2,306", quote=OPERATIONS, name="a", year="2025"):
    return {"name": name, "value": value, "year": year, "file": "A 10-K 2025.txt", "quote": quote}


def proved(fig=None, verdict=RIGHT, numbers=None, calc="a", around="", **more):
    answer = Answer(fig or figure(), verdict, numbers if numbers is not None else [number()], calc, **more)
    prove.prove(answer, SOURCES, around)
    return answer


def test_a_comma_in_the_filing_is_no_fault():
    answer = proved(numbers=[number("2306")])
    assert (answer.faults, answer.marks, answer.result) == ([], [], 2306)
    assert (answer.spots[0].years, answer.spots[0].power, answer.spots[0].row) == (
        [2025],
        6,
        "Net cash from operations",
    )


def test_part_of_a_number_or_an_invented_line_is_no_proof():
    assert proved(numbers=[number("306")]).faults
    assert proved(numbers=[number(quote="Net cash from operations | $2,306 | $1,820")]).faults
    assert proved(numbers=[]).faults


def test_another_column_is_marked():
    fig = figure("1,819", "1819000000")
    assert "column of 2024" in proved(fig, numbers=[number("1,819")]).marks[0]
    assert proved(fig, numbers=[number("1,819", year="2024")]).marks == []


def test_a_bare_number_as_a_quote_is_marked():
    answer = proved(figure("13.4%", "13.4", 0, 1, "percent"), numbers=[number("13.4%", "13.4%")])
    assert "bare number" in answer.marks[0]
    assert answer.spots[0].heading == "Canada"


def test_a_scale_or_a_constant_that_is_made_to_fit_is_marked():
    small = figure("$2.3m", "2300000", 6, 1)
    assert any("scale" in mark for mark in proved(small, calc="a/1000").marks)
    assert proved(figure("$2.3bn", "2300000000", 9, 1), calc="a/1000").marks == []
    other = proved(figure("$2.5bn", "2500000000", 9, 1), calc="a/1000+0.2")
    assert "0.2 comes from no filing" in other.faults[0]


def test_an_amount_per_share_is_not_in_millions():
    row = "Diluted earnings per share | $8.98 | $7.46 | $6.08"
    assert proved(figure("$8.98", "8.98", 0, 2), numbers=[number("8.98", row)]).marks == []


def test_a_rough_amount_needs_a_word_that_says_so():
    margin = figure("50%", "50", 0, 0, "percent")
    numbers = [number("1,181", "Capital spending | (910) | (1,181) | (1,615)", "a", "2024"), number(name="b")]
    exact = proved(margin, numbers=numbers, calc="a/b*100")
    assert exact.faults
    rough = proved(margin, numbers=numbers, calc="a/b*100", around="margin of about ")
    assert not rough.faults and any("rough" in mark for mark in rough.marks)


@pytest.mark.parametrize(
    "printed,calc,holds",
    [
        ("doubled", "a/b", False),
        ("four-fifths", "b/a", True),
        ("a third", "b/a", False),
        ("three quarters", "b/a", True),
    ],
)
def test_an_amount_in_words_is_compared(printed, calc, holds):
    fig = figure(printed, None, 0, 0, "number")
    answer = proved(fig, numbers=[number(), number("1,819", name="b", year="2024")], calc=calc)
    assert (not answer.faults) is holds


def test_wrong_although_the_number_matches_is_marked():
    assert "itself matches" in proved(verdict=WRONG, why="It is 2024.").marks[0]


def test_the_correction_is_written_by_code_and_compared():
    fig = figure("21%", "21", 0, 0, "percent")
    numbers = [number(), number("1,819", name="b", year="2024")]
    good = proved(fig, WRONG, numbers, "(a-b)/b*100", correct="27%", why="x")
    assert good.correction == "27" and good.marks == []
    bad = proved(fig, WRONG, numbers, "(a-b)/b*100", correct="29%", why="x")
    assert any("its sum gives 27" in mark for mark in bad.marks)


def test_where_a_wrong_figure_stands_instead():
    row = "Segment profit margin | 12.2% | 10.9% | 9.7%"
    answer = proved(
        figure("13.4", "13.4", 0, 1, "percent"),
        WRONG,
        [number("12.2%", row)],
        correct="12.2%",
        why="Other row.",
    )
    assert "under Canada, column 2025" in answer.why


def test_compound_growth_needs_the_right_years():
    fig = figure("12.6%", "12.6", 0, 1, "percent")
    numbers = [number(), number("1,819", name="b", year="2024")]
    assert any(
        "not 2 years apart" in mark for mark in proved(fig, numbers=numbers, calc="a/b", years=2).marks
    )


def test_a_number_that_the_sum_does_not_use_is_dropped():
    assert proved(numbers=[number(), number("1,819", name="b", year="2024")]).faults == []


def test_the_scale_of_a_sentence():
    line = "We had $13.7 billion of commercial paper at year end."
    answer = proved(figure("$13.7bn", "13700000000", 9, 1), numbers=[number("13.7", line)])
    assert (answer.faults, answer.marks) == ([], [])


def test_text_around_the_list_and_a_cut_end_lose_nothing():
    assert [
        one["id"]
        for one in objects('As [Paragraph 3] says: [{"id": 1}, {"id": 2, "a": {"b": 1}}, {"id": 3, ')
    ] == [1, 2]


def _read(verdict, faults=(), result=None):
    return Answer(figure(), verdict, faults=list(faults), result=result)


def doubled(before, new, calc="a/b", printed="doubled"):
    quote = f"Commercial paper | {new} | 100"
    source = {"A 10-K 2025.txt": Source("A 10-K 2025.txt", f"X | 2025 | 2024\n{quote}\n")}
    numbers = [number(str(new), quote), number("100", quote, "b", "2024")]
    answer = Answer(figure(printed, None, 0, 0, "number"), RIGHT, numbers, calc)
    prove.prove(answer, source, before)
    return answer.level


@pytest.mark.parametrize(
    "before,new,level",
    [("more than ", 254, "checked"), ("more than ", 210, "checked"), ("more than ", 193, "failed"),
     ("more than ", 340, "failed"),
     ("nearly ", 190, "checked"), ("nearly ", 193, "checked"), ("nearly ", 210, "failed"),
     ("", 193, "checked"), ("", 254, "failed")],
)  # fmt: skip
def test_words_before_a_word(before, new, level):
    assert doubled(before, new) == level
    assert doubled(before, new, "(a/b-1)*100") == level


def test_a_sum_that_is_bent_never_counts():
    assert doubled("more than ", 254, "round(a/b-0.5)") == "failed"
    assert prove.bent("(a/b+c/d+e/f)/3*100", "23.0%") is None and prove.bent("a/b*52", "ten") is None
    assert "own figure" in prove.bent("(a/b+c/d+e/f)*100/23.0", "23.0%")


def test_when_a_figure_is_looked_at_again(monkeypatch):
    monkeypatch.setattr(prove, "READINGS", 2)
    assert cause([_read(RIGHT), _read(RIGHT, ["x"])]) == ""
    assert cause([_read(RIGHT)]) == "a reading is missing"
    assert cause([_read(RIGHT), _read(WRONG)]) == "the readings differ"
    assert cause([_read(RIGHT, ["x"]), _read(RIGHT, ["x"])]) == "no proof holds"
    assert cause([_read(OPEN), _read(NONE)]) == ""
    assert (
        cause([_read(WRONG, result=Decimal(10)), _read(WRONG, result=Decimal(12))])
        == "the corrections differ"
    )


def test_one_later_look_never_outvotes_two_readings():
    answer, disputed = choose([_read(RIGHT, ["x"]), _read(RIGHT, ["x"])], _read(WRONG), figure())
    assert (answer.verdict, disputed) == (RIGHT, True)
    assert choose([_read(RIGHT), _read(WRONG)], _read(WRONG), figure())[0].verdict == WRONG
    assert choose([_read(OPEN), _read(NONE)], None, figure())[0].verdict == OPEN
    assert choose([], None, figure())[0].faults


def test_a_length_of_time_keeps_its_decimals(tmp_path):
    (tmp_path / "d.md").write_text("Net debt was paid back in 4.1 years and over 12 months.")
    found = {one.printed: one for one in prove.candidates(read(tmp_path / "d.md"))}
    assert (found["4.1 years"].value, found["4.1 years"].decimals) == (Decimal("4.1"), 1)
    quote = "Net debt | 443 | 410"
    source = {"A 10-K 2025.txt": Source("A 10-K 2025.txt", f"X | 2025 | 2024\n{quote}\n")}
    for value, level in (("443", "failed"), ("410", "checked")):  # 4.43 is not 4.1
        answer = Answer(found["4.1 years"], RIGHT, [number(value, quote)], "a/100")
        prove.prove(answer, source)
        assert answer.level == level
    assert (found["12 months"].value, found["12 months"].decimals) == (Decimal("12"), 0)


def test_a_value_may_carry_its_scale_word():
    line = "We had $13.7 billion of commercial paper at year end."
    answer = proved(figure("$13.7bn", "13700000000", 9, 1), numbers=[number("$13.7 billion", line)])
    assert (answer.level, answer.marks, answer.result) == ("checked", [], Decimal("13.7"))
    assert prove.amount("13.7 billion people") is None
