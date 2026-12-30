"""`veriledger check draft.docx`, or a folder of drafts, and `veriledger add filing.htm`"""

from __future__ import annotations

import argparse
import itertools
import os
import re
import sys
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from .. import edgar
from ..claude import LimitReached
from ..parse import Snapshot
from . import check, prove, report
from .figures import Figure
from .read import KINDS, Draft, DraftError, read

OWN = Path("my-filings")


def add(commands: Any) -> None:
    parser = commands.add_parser(
        "check", help="compare the figures of a draft with the filings and write a page to sign"
    )
    parser.add_argument(
        "draft", type=Path, help=".docx, .xlsx, .csv, .md or .txt, or a folder of them; it is never changed"
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="folder for the results (default: beside the draft); every draft of a folder gets one inside it",
    )
    parser.add_argument("--yes", action="store_true", help="start without asking")
    parser.add_argument("--fresh", action="store_true", help="forget what an earlier run was told")
    parser.add_argument("--sample", action="store_true", help="mark the page as a sample")
    parser.add_argument("--model", default=os.environ.get("VERILEDGER_MODEL", "claude-sonnet-5-6"))
    _filings(parser)
    parser.add_argument("--replay", action="store_true", help="show a finished run again, without a model")
    parser.set_defaults(run=_check)

    more = commands.add_parser("add", help="add a 10-K that you saved from sec.gov, for any company")
    more.add_argument(
        "filing", type=Path, nargs="+", help="the main document of the 10-K, saved as page source (.htm)"
    )
    more.add_argument(
        "--url", help="its address on sec.gov, so that the report can link to it (one filing at a time)"
    )
    more.add_argument("--to", type=Path, default=OWN, help=f"folder for your filings (default: {OWN})")
    more.set_defaults(run=_add)

    known = commands.add_parser("filings", help="list the filings that a draft is compared with")
    _filings(known)
    known.set_defaults(run=_list)


def _filings(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--snapshot", type=Path, default=Path("data/snapshot"), help="folder with the filings"
    )
    parser.add_argument("--own", type=Path, default=OWN, help="folder with the filings that you added")


def _open(args: argparse.Namespace) -> Snapshot:
    return Snapshot(args.snapshot, *([args.own] if (args.own / "manifest.json").is_file() else []))


def _add(args: argparse.Namespace) -> int:
    if args.url and len(args.filing) > 1:
        raise ValueError("--url belongs to one filing: add them one by one")
    for path in args.filing:
        filing = edgar.add_own(path, args.to, args.url)
        print(f"Added: {filing.company}, {filing.form} for the year to {filing.period_end}.")
    return 0


def _list(args: argparse.Namespace) -> int:
    for filing in sorted(_open(args).filings, key=lambda one: (one.company.lower(), one.period_end)):
        print(f"{filing.company}, {filing.form} for the year to {filing.period_end}")
    return 0


def _check(args: argparse.Namespace) -> int:
    folder = args.draft.is_dir()
    jobs, unread = _jobs(args) if folder else ([_job(args.draft, args.out)], 0)
    snapshot = _open(args)
    filings = snapshot.filings  # an unusable folder is said before any question
    for job in jobs:
        if args.fresh and not args.replay:
            job.saved.unlink(missing_ok=True)
        print(f"{job.draft.name}: {len(job.figures)} possible figures found.")
    if any(job.figures for job in jobs) and not args.replay and not _agreed(args, jobs, len(filings)):
        print("Nothing was sent and nothing was written.")
        return 1
    failed = 0
    for n, job in enumerate(jobs, 1):
        if folder:
            print(f"\n{n} of {len(jobs)}: {job.draft.name}")
        try:
            failed += _one(args, job, snapshot)
        except (LimitReached, KeyboardInterrupt) as error:
            why = "the plan's limit was reached" if isinstance(error, LimitReached) else "stopped by you"
            print(f"\nNot finished: {why}. What was answered is saved: run the same command to go on.")
            return 1
    if folder:
        print(f"\n{len(jobs)} drafts done{f', {unread} could not be read' if unread else ''}.")
    return 1 if unread or failed else 0


@dataclass(frozen=True)
class Job:
    """One draft, its figures, and where its reports go."""

    draft: Draft
    figures: list[Figure]
    file: str
    out: Path

    @property
    def saved(self) -> Path:
        return self.out / "answers.jsonl"


def _job(path: Path, out: Path | None, taken: Collection[str] = ()) -> Job:
    draft = read(path)
    file = re.sub(r"[^\w-]+", "-", f"{path.stem}-{path.suffix[1:]}").strip("-") or "draft"
    names = (file if n == 1 else f"{file}-{n}" for n in itertools.count(1))
    file = next(name for name in names if name.lower() not in taken)
    return Job(draft, prove.candidates(draft), file, out or path.resolve().parent / f"{file}-check")


def _jobs(args: argparse.Namespace) -> tuple[list[Job], int]:
    """Every draft that lies in the folder itself. What isn't read is named, never passed over in silence."""
    jobs, unread = [], 0
    for path in sorted(args.draft.iterdir()):
        if path.is_dir() or path.name.startswith((".", "~$")):  # reports, hidden files, locks of an open file
            continue
        if path.suffix.lower() not in KINDS:
            print(f"{path.name}: left out, it isn't one of {', '.join(KINDS)}.")
            continue
        try:
            job = _job(path, None, {job.file.lower() for job in jobs})
        except (DraftError, OSError) as error:
            unread += 1
            print(f"{path.name}: NOT READ, {error}.")
            continue
        jobs.append(replace(job, out=args.out / f"{job.file}-check") if args.out else job)
    if not jobs:
        raise ValueError(f"there is no draft to read in {args.draft}")
    return jobs, unread


def _one(args: argparse.Namespace, job: Job, snapshot: Snapshot) -> int:
    """Checks one draft and writes its reports. Returns 1 if some figures stayed without an answer."""
    reader = check.Saved(
        job.saved,
        check.bound(job.draft, snapshot, args.model),
        None if args.replay else prove.Reader(args.model),
    )
    result = check.run(
        job.draft, snapshot, reader, args.model, job.out / "proof", lambda line: print(line, flush=True)
    )
    job.out.mkdir(parents=True, exist_ok=True)
    today = date.today()
    pages = {
        "html": report.to_html(result, today, job.file, args.sample),
        "csv": report.to_csv(result),
        "json": report.to_json(result, today),
    }
    for kind, text in pages.items():
        path = job.out / f"report.{kind}"
        new = path.with_suffix(f".{kind}.new")
        new.write_text(text, encoding="utf-8", newline="")
        new.replace(path)  # never half a report
    print(f"\n{report.headline(result)[0]}")
    left = len(result.of(check.UNCHECKED))
    if left and result.failures:
        print(f"{left} figures got no answer ({result.failures[-1]}). Run the same command to ask again.")
    print(
        f"{result.calls} model call{'s' * (result.calls != 1)}, {result.seconds:.0f} s\n{job.out / 'report.html'}"
    )
    return 1 if left and result.failures else 0


def _agreed(args: argparse.Namespace, jobs: list[Job], filings: int) -> bool:
    calls = sum(len(prove.batches(job.figures, job.draft, half=False)) for job in jobs)
    print(f"This takes about {calls} to {calls * 2} model calls.")
    if any(job.saved.exists() for job in jobs):
        print("An earlier run is there. What it was told about this same draft isn't asked again.")
    print(
        f"The whole draft and what is needed of {filings} filings go to Claude, through the claude program."
    )
    if args.yes:
        return True
    if not sys.stdin.isatty():
        raise ValueError("add --yes to start without a question")
    try:
        return input("Start? [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
