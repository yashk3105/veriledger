"""The snapshot and the parser. No test here uses the network."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from veriledger import edgar, parse

ROOT = Path(__file__).resolve().parent.parent

SNAPSHOT = ROOT / "data" / "snapshot"
CONTACT = "Test Person test-contact@example.org"


@pytest.fixture(scope="session")
def snapshot() -> parse.Snapshot:
    return parse.Snapshot(SNAPSHOT)


# --- snapshot ------------------------------------------------------------------------------------


def test_snapshot_is_complete_and_small(snapshot):
    assert [f.accession for f in snapshot.filings] == [f.accession for f in edgar.FILINGS]
    assert len(snapshot.filings) == 12 and len({f.cik for f in snapshot.filings}) == 9
    named = {row["file"] for part in snapshot.manifest.values() for row in part}
    assert named | {"manifest.json"} == {f.name for f in SNAPSHOT.iterdir()}
    assert sum(f.stat().st_size for f in SNAPSHOT.iterdir()) < edgar.SIZE_LIMIT


def test_every_hash_matches(snapshot):
    for part in snapshot.manifest.values():
        for row in part:
            snapshot.read(row["file"], row["sha256"])
    with pytest.raises(ValueError):
        snapshot.read(snapshot.filings[0].file, "0" * 64)


def test_unknown_keys(snapshot):
    for call in (snapshot.filing, snapshot.text, snapshot.sections):
        with pytest.raises(KeyError):
            call("0000000000-00-000000")
    with pytest.raises(KeyError):
        snapshot.facts(1)


def test_sections_cover_the_text(snapshot):
    for filing in snapshot.filings:
        sections, text = snapshot.sections(filing.accession), snapshot.text(filing.accession)
        assert len(sections) > 15 and sections[0].start == 0 and sections[-1].end == len(text)
        assert all(a.end == b.start for a, b in zip(sections, sections[1:], strict=False))


def test_inline_facts_agree_with_the_secs_own_reading(snapshot):
    """companyfacts is the SEC's reading of the same filings: a check of sign, scale and period."""
    compared = 0
    for filing in snapshot.filings:
        facts = [f for f in snapshot.facts(filing.cik) if f.accession == filing.accession]
        theirs = {(f.concept, f.start, f.end, f.unit): f.value for f in facts if f.source == "companyfacts"}
        for fact in facts:
            key = (fact.concept, fact.start, fact.end, fact.unit)
            if fact.source == "inline" and not fact.dimensions and key in theirs:
                if fact.concept != "dei:EntityListingParValuePerShare":  # the SEC rounds this one
                    assert theirs[key] == fact.value, (filing.ticker, key)
                compared += 1
    assert compared > 8000


# --- parser --------------------------------------------------------------------------------------

SMALL = b"""<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
<head><title>no</title><script defer>var x = 1 < 2;</script></head><body>
<div style="display:none"><ix:header><ix:resources>
<xbrli:context id="d"><xbrli:entity><xbrli:segment>
<xbrldi:explicitMember dimension="a:Axis">a:PartMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
<xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate>
</xbrli:period></xbrli:context>
<xbrli:context id="i"><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<p>Costs were <ix:nonNumeric name="a:Text" contextRef="d">split <ix:nonFraction name="a:Cost" contextRef="d"
 unitRef="u" scale="9" decimals="-8"
 format="ixt:num-dot-decimal">1.2</ix:nonFraction> billion</ix:nonNumeric>.</p>
<table><tr><td>Loss</td><td>$</td><td>(<ix:nonFraction name="a:Loss" contextRef="d" unitRef="u" scale="6"
 sign="-" decimals="-6" format="ixt:num-dot-decimal"><ix:nonFraction name="a:Same" contextRef="i" unitRef="u"
 scale="6" decimals="-6" format="ixt:num-dot-decimal">1,234</ix:nonFraction></ix:nonFraction></td><td>)</td>
<td> </td><td><ix:nonFraction name="a:Zero" contextRef="i" unitRef="u" scale="6" decimals="-6"
 format="ixt:fixed-zero">-</ix:nonFraction></td></tr></table></body></html>"""


def test_parser_reads_sign_scale_dimensions_and_nested_tags():
    root = parse.parse_document(SMALL)
    facts = {f.concept: f for f in parse.inline_facts(root, "x", date(2026, 1, 1))}
    assert facts["a:Cost"].value == Decimal("1.2E9") and facts["a:Cost"].decimals == -8
    assert facts["a:Loss"].value == Decimal(-1_234_000_000) and facts["a:Same"].value == Decimal(
        1_234_000_000
    )
    assert facts["a:Loss"].dimensions == {"a:Axis": "a:PartMember"} and facts["a:Same"].start is None
    assert facts["a:Zero"].value == 0 and facts["a:Loss"].unit == "USD"
    assert parse.plain_text(root) == "Costs were split 1.2 billion.\nLoss | $(1,234) | -\n"


@pytest.mark.parametrize(
    ("text", "fmt", "value"),
    [("seven thousand", "ixt-sec:numwordsen", 7000), ("twenty-one", "ixt-sec:numwordsen", 21),
     ("no", "ixt-sec:numwordsen", 0), ("1.234,5", "ixt:num-comma-decimal", "1234.5"),
     ("—", "ixt:fixed-zero", 0)],
)  # fmt: skip
def test_number_formats(text, fmt, value):
    assert parse.read_number(text, fmt) == Decimal(value)


@pytest.mark.parametrize(
    ("text", "fmt"), [("12", "ixt:new-format"), ("a few", "ixt-sec:numwordsen"), ("", "")]
)
def test_unreadable_numbers_are_errors(text, fmt):
    with pytest.raises(parse.ParseError):
        parse.read_number(text, fmt)


# --- downloads (against a made-up server) --------------------------------------------------------


def client(tmp_path, answer) -> edgar.EdgarClient:
    return edgar.EdgarClient(tmp_path, httpx.MockTransport(answer))


@pytest.mark.parametrize("status", [403, 429])
def test_a_refusal_stops_everything_and_never_shows_the_contact(tmp_path, monkeypatch, status):
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setattr(edgar, "MIN_INTERVAL_S", 0)
    seen = []

    def refuse(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(status, text=f"Dear {CONTACT}, " + "x" * 900)

    sec = client(tmp_path, refuse)
    messages = []
    for _ in range(2):
        with pytest.raises(edgar.SecRefused) as error:
            sec.get("https://www.sec.gov/a")
        messages.append(str(error.value))
    assert seen == [CONTACT]  # asked once, with the contact
    kept = (tmp_path / "last_error.json").read_text()
    assert len(json.loads(kept)["start_of_page"]) == 500 and json.loads(kept)["status"] == status
    assert CONTACT not in kept + "".join(messages) + repr(sec)


def test_no_answer_is_tried_three_times_without_showing_the_contact(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setattr(edgar, "MIN_INTERVAL_S", 0)

    def fail(request):
        raise httpx.ConnectError(f"no route, {CONTACT}")

    sec = client(tmp_path, fail)
    with pytest.raises(RuntimeError) as error:
        sec.get("https://www.sec.gov/a")
    assert sec.requests == 3 and CONTACT not in str(error.value) and error.value.__cause__ is None


def test_no_download_without_a_contact_or_from_elsewhere(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    sec = client(tmp_path, lambda request: pytest.fail("a request was sent"))
    with pytest.raises(edgar.NoContact, match="contact address"):
        sec.get("https://www.sec.gov/a")
    with pytest.raises(ValueError):
        sec.get("https://example.org/a")


def test_a_file_saved_by_hand_gets_the_same_checks(tmp_path, monkeypatch, snapshot):
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    filing = snapshot.filing("0000320193-26-000026")
    body = snapshot.read(filing.file, filing.sha256)
    saved = tmp_path / "aapl-20260926.htm"
    saved.write_bytes(body)
    sec = client(tmp_path / "cache", lambda request: pytest.fail("a request was sent"))
    assert edgar.add_file(saved, sec).accession == filing.accession
    missing = edgar.ingest(tmp_path / "snapshot", sec, offline=True)
    assert len(missing) == 11
    copy = parse.Snapshot(tmp_path / "snapshot")
    assert copy.filings[0].sha256 == filing.sha256 and copy.text(filing.accession)
    assert CONTACT not in (tmp_path / "snapshot" / "manifest.json").read_text()
    for name, content in [
        ("aapl-20260926.htm", body[: len(body) // 2]),
        ("ko-20251231.htm", body),
        ("x.htm", body),
    ]:
        (tmp_path / name).write_bytes(content)
        with pytest.raises(edgar.WrongFile):
            edgar.add_file(tmp_path / name, sec)
