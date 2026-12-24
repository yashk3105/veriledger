"""Gets filings and company facts from the SEC, once each, and builds the snapshot.

This is the only module that uses the network. A 403 or 429 ends the run: it is never worked around.
A filing that a person saved in a browser goes through the same checks (`ingest --from-file`).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, NamedTuple

import httpx

from veriledger import parse
from veriledger.models import Filing

MIN_INTERVAL_S = 1.0  # the SEC allows 10 requests a second; this needs about 20 in all
RETRIES = 2
SIZE_LIMIT = 25_000_000  # the whole snapshot, compressed
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{document}"

COMPANIES = {
    "MSFT": ("Microsoft", 789019),
    "GE": ("General Electric", 40545),
    "MMM": ("3M", 66740),
    "PG": ("Procter & Gamble", 80424),
    "MO": ("Altria", 764180),
    "JPM": ("JPMorgan Chase", 19617),
    "AAPL": ("Apple", 320193),
    "TJX": ("TJX", 109198),
    "KO": ("Coca-Cola", 21344),
}


class Listed(NamedTuple):
    """A 10-K as the SEC's index of filings (data.sec.gov/submissions) describes it."""

    ticker: str
    accession: str
    period_end: str
    filed: str
    document: str

    @property
    def cik(self) -> int:
        return COMPANIES[self.ticker][1]

    @property
    def url(self) -> str:
        folder = self.accession.replace("-", "")
        return ARCHIVE_URL.format(cik=self.cik, folder=folder, document=self.document)


# Microsoft's segments changed between its two filings; GE split off its energy business.
FILINGS = [
    Listed("MSFT", "0001193125-26-323660", "2026-06-30", "2026-07-29", "msft-20260630.htm"),
    Listed("MSFT", "0000950170-24-087843", "2024-06-30", "2024-07-30", "msft-20240630.htm"),
    Listed("GE", "0000040545-25-000015", "2024-12-31", "2025-02-03", "ge-20241231.htm"),
    Listed("GE", "0000040545-24-000027", "2023-12-31", "2024-02-02", "ge-20231231.htm"),
    Listed("MMM", "0000066740-26-000014", "2025-12-31", "2026-02-03", "mmm-20251231.htm"),
    Listed("MMM", "0000066740-25-000006", "2024-12-31", "2025-02-05", "mmm-20241231.htm"),
    Listed("PG", "0000080424-26-000103", "2026-06-30", "2026-08-04", "pg-20260630.htm"),
    Listed("MO", "0000764180-26-000017", "2025-12-31", "2026-02-25", "mo-20251231.htm"),
    Listed("JPM", "0001628280-26-008131", "2025-12-31", "2026-02-13", "jpm-20251231.htm"),
    Listed("AAPL", "0000320193-26-000026", "2026-09-26", "2026-11-03", "aapl-20260926.htm"),
    Listed("TJX", "0000109198-26-000008", "2026-01-31", "2026-03-31", "tjx-20260131.htm"),
    Listed("KO", "0001628280-26-010047", "2025-12-31", "2026-02-20", "ko-20251231.htm"),
]


class SecRefused(RuntimeError):
    """The SEC answered 403 or 429. Stop, and ask a person."""


class NoContact(RuntimeError):
    """Nobody has said yet who is asking."""


class WrongFile(ValueError):
    """The file isn't the filing it should be, or was changed while it was saved."""


class EdgarClient:
    """The contact address is sent to the SEC only. It is never stored, printed or put into an error."""

    def __init__(self, cache: Path = Path("data/cache"), transport: httpx.BaseTransport | None = None):
        self.cache = Path(cache)
        self.requests = 0
        self._last = float("-inf")
        self._refused = False
        self._contact = os.environ.get("SEC_USER_AGENT", "").strip()
        self._http = httpx.Client(
            headers={"User-Agent": self._contact, "Accept-Encoding": "gzip, deflate"},
            timeout=httpx.Timeout(60, connect=15),
            transport=transport,
            follow_redirects=False,
        )

    def _path(self, url: str) -> Path:
        return self.cache / url.split("://", 1)[1].replace("/", "_")

    def cached(self, url: str) -> tuple[bytes, str] | None:
        """The body and the time it was fetched, if it was fetched before."""
        body, stamp = self._path(url), Path(f"{self._path(url)}.time")
        return (body.read_bytes(), stamp.read_text().strip()) if body.exists() and stamp.exists() else None

    def store(self, url: str, body: bytes, fetched_at: str) -> None:
        self.cache.mkdir(parents=True, exist_ok=True)
        self._path(url).write_bytes(body)
        Path(f"{self._path(url)}.time").write_text(fetched_at)

    def get(self, url: str) -> tuple[bytes, str]:
        """A cached file is never fetched again."""
        if (hit := self.cached(url)) is None:
            body = self._fetch(url)
            hit = body, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.store(url, *hit)
        return hit

    def _fetch(self, url: str) -> bytes:
        if httpx.URL(url).host not in ("www.sec.gov", "data.sec.gov"):
            raise ValueError(f"not an address of the SEC: {url}")
        if not self._contact:
            raise NoContact(
                "The SEC wants a contact address from automated tools. Set it for this command, for example "
                'SEC_USER_AGENT="Your Name you@example.com" python -m veriledger.edgar'
            )
        if self._refused:
            raise SecRefused("the SEC refused an earlier request of this run")
        for attempt in range(RETRIES + 1):
            time.sleep(max(0.0, self._last + MIN_INTERVAL_S - time.monotonic()))
            self._last = time.monotonic()
            self.requests += 1
            try:
                response = self._http.get(url)
            except httpx.TransportError as error:
                if attempt == RETRIES:
                    raise RuntimeError(f"no answer from the SEC for {url}: {type(error).__name__}") from None
                continue
            if response.status_code in (403, 429):
                self._refused = True
                self._keep_error(url, response)
                raise SecRefused(f"the SEC answered {response.status_code} for {url}; see last_error.json")
            if response.status_code >= 500 and attempt < RETRIES:
                continue
            if response.status_code != 200:
                self._keep_error(url, response)
                raise RuntimeError(f"the SEC answered {response.status_code} for {url}")
            return response.content
        raise AssertionError("unreachable")

    def _keep_error(self, url: str, response: httpx.Response) -> None:
        self.cache.mkdir(parents=True, exist_ok=True)
        page = response.text.replace(self._contact, "[contact]")[:500]
        error = {"url": url, "status": response.status_code, "start_of_page": page}
        (self.cache / "last_error.json").write_text(json.dumps(error, indent=1))


def check_filing(body: bytes, listed: Listed) -> None:
    """The document must be readable and say itself that it is this company's 10-K for this period."""
    try:
        root = parse.parse_document(body)
        facts = parse.inline_facts(root, listed.accession, date.fromisoformat(listed.filed))
    except (ValueError, SyntaxError) as error:  # lxml's XMLSyntaxError is a SyntaxError
        hint = "save the page source as it is (HTML only), not the browser's own version of the page"
        raise WrongFile(f"{listed.document} can't be read as inline XBRL: {error}; {hint}") from error
    said = parse.cover_page(root)
    if said.get("dei:DocumentType") != "10-K":
        raise WrongFile(f"{listed.document}: the document type is {said.get('dei:DocumentType')!r}")
    if int(said.get("dei:EntityCentralIndexKey") or 0) != listed.cik:
        raise WrongFile(f"{listed.document}: it belongs to CIK {said.get('dei:EntityCentralIndexKey')}")
    if not any(fact.end.isoformat() == listed.period_end for fact in facts):
        raise WrongFile(f"{listed.document}: no figure for {listed.period_end}")
    if len(facts) < 500:
        raise WrongFile(f"{listed.document}: only {len(facts)} figures, so it isn't complete")


def _store(root: Path, name: str, body: bytes) -> dict[str, str]:
    (root / name).write_bytes(gzip.compress(body, 9, mtime=0))
    return {"file": name, "sha256": hashlib.sha256(body).hexdigest()}


def ingest(
    root: Path = Path("data/snapshot"), client: EdgarClient | None = None, offline: bool = False
) -> list[Listed]:
    """Builds the snapshot and its manifest from the cache, then from the SEC. Returns what is missing.

    The files keep the bytes that were received. sec.gov adds a script tag with a changing number to
    each download, so the hash proves that a file wasn't altered here, not that a new download is equal.
    """
    client = client or EdgarClient()
    fetch = client.cached if offline else client.get
    root.mkdir(parents=True, exist_ok=True)
    filings: list[dict[str, Any]] = []
    companyfacts: list[dict[str, Any]] = []
    missing: list[Listed] = []
    for listed in FILINGS:
        if (hit := fetch(listed.url)) is None:
            missing.append(listed)
            continue
        body, fetched_at = hit
        check_filing(body, listed)
        filing = Filing(
            ticker=listed.ticker,
            company=COMPANIES[listed.ticker][0],
            cik=listed.cik,
            form="10-K",
            accession=listed.accession,
            period_end=date.fromisoformat(listed.period_end),
            filed=date.fromisoformat(listed.filed),
            url=listed.url,
            fetched_at=fetched_at,
            **_store(root, f"{listed.accession}.htm.gz", body),
        )
        filings.append(filing.model_dump(mode="json"))
    for ticker in dict.fromkeys(f["ticker"] for f in filings):
        cik = COMPANIES[ticker][1]
        url = FACTS_URL.format(cik=cik)
        if hit := fetch(url):
            stored = _store(root, f"companyfacts-{ticker}.json.gz", hit[0])
            companyfacts.append({"ticker": ticker, "cik": cik, "url": url, "fetched_at": hit[1], **stored})
    manifest = {"filings": filings, "companyfacts": companyfacts}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    size = sum(f.stat().st_size for f in root.iterdir())
    if size > SIZE_LIMIT:
        raise RuntimeError(f"the snapshot has {size:,} bytes; the limit is {SIZE_LIMIT:,}")
    return missing


def add_file(path: Path, client: EdgarClient | None = None, fetched_at: str | None = None) -> Listed:
    """Takes a filing that a person saved by hand. The file name says which one it is.

    Without `fetched_at`, the time comes from the file itself.
    """
    client = client or EdgarClient()
    matches = [listed for listed in FILINGS if listed.document == path.name]
    if not matches:
        raise WrongFile(f"{path.name} isn't one of: {', '.join(f.document for f in FILINGS)}")
    body = path.read_bytes()
    check_filing(body, matches[0])
    saved = datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    client.store(matches[0].url, body, fetched_at or saved)
    return matches[0]


def add_own(path: Path, root: Path, url: str | None = None) -> Filing:
    """Adds any company's 10-K that a person saved. Its own cover page says whose it is and for which year."""
    body = path.read_bytes()
    try:
        page = parse.parse_document(body)
        said = parse.cover_page(page)
    except (ValueError, SyntaxError) as error:
        raise WrongFile(
            f"{path.name} can't be read: {error}. Save the page source of the 10-K (HTML only)"
        ) from error
    if said.get("dei:DocumentType") != "10-K":
        raise WrongFile(
            f"{path.name} doesn't say that it is a 10-K (it says {said.get('dei:DocumentType')!r})"
        )
    company, cik = said.get("dei:EntityRegistrantName"), said.get("dei:EntityCentralIndexKey")
    facts = parse.inline_facts(page, "own", date.today())
    if not company or not cik or len(facts) < 100:
        raise WrongFile(f"{path.name} isn't a complete 10-K: the cover page or the figures are missing")
    end = max(Counter(fact.end for fact in facts if fact.start and 340 < (fact.end - fact.start).days < 380).items(),
              key=lambda one: one[1])[0]  # fmt: skip
    accession = f"own-{int(cik)}-{end}"
    if url:
        found = re.fullmatch(
            r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/(\d{10})(\d\d)(\d{6})/[\w.-]+", url
        )
        if not found or int(found[1]) != int(cik):
            raise WrongFile("--url must be the address of this company's document on www.sec.gov/Archives")
        accession = f"{found[2]}-{found[3]}-{found[4]}"
    root.mkdir(parents=True, exist_ok=True)
    listed = root / "manifest.json"
    manifest = json.loads(listed.read_text()) if listed.is_file() else {"filings": [], "companyfacts": []}
    saved = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    filing = Filing(
        ticker=said.get("dei:TradingSymbol") or "",
        company=" ".join(company.split()),
        cik=int(cik),
        form="10-K",
        accession=accession,
        period_end=end,
        filed=saved.date(),  # the day it was saved: the document doesn't say when it was filed
        url=url or "",
        fetched_at=saved.strftime("%Y-%m-%dT%H:%M:%SZ"),
        **_store(root, f"{accession}.htm.gz", body),
    )
    same = lambda row: row["cik"] == filing.cik and row["period_end"] == str(end)  # noqa: E731
    manifest["filings"] = [row for row in manifest["filings"] if not same(row)] + [
        filing.model_dump(mode="json")
    ]
    new = root / "manifest.json.new"
    new.write_text(json.dumps(manifest, indent=1) + "\n")
    new.replace(listed)
    return filing


if __name__ == "__main__":  # builds data/snapshot again
    for listed in ingest():
        print(f"missing: {listed.url}")
