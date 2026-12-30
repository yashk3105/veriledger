# Using VeriLedger

[Back to the project](../README.md) · [How it works](./HOW-IT-WORKS.md) · [The test and its results](./EVIDENCE.md)

## What you get

```bash
veriledger check samples/results-summary.docx
```

> **Don't send it yet: 4 of 11 figures are wrong, 1 needs a person.**

| The draft says | The filing gives | Why |
| --- | --- | --- |
| Operating income for fiscal 2026 was $128.5 billion | $155.2 billion | last year's column |
| P&G's long-lived assets in the United States exceeded those abroad by $240 million | $2,400 million | wrong scale |
| Core selling, general and administrative expense was 27.5% of net sales | 27.1% | the restructuring wasn't taken out |
| Cash flow from operating activities: 19,565 | 19,556 | two digits swapped |

The page beside your draft shows, for each of them, the row, the year, the line of the filing under its own headings, and the sum. You decide with one click per open figure, add a note if you want one, and sign once at the end. The same content is there as `.csv` and `.json`. Here is [the finished page](https://yashk3105.github.io/veriledger/report.html). The draft is invented, the filings are real.

The draft itself is never changed. It can be a Word, Excel, `.csv`, `.md` or `.txt` file, or a folder of them.

## A proof that outlives the check

Beside every report lies a folder `proof`: each answer with its quotes and its sum, the text of the filings, and one short program without dependencies. Anyone can confirm the whole record later, without AI, without this project and without the network:

```bash
python3 proof/check_record.py proof --seal THE_SEAL --draft results-summary.docx
```

The seal is printed in the report. If one figure, quote or sum of the record is changed afterwards, it no longer fits the seal.

## Try it

You need macOS or Linux, Python 3.11 or newer, and the [`claude`](https://claude.com/claude-code) program with a login.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
veriledger check samples/results-summary.docx
```

Before it starts, it says how many calls it needs and what is sent to the AI reviewer, and asks. Ctrl-C stops it, and the same command goes on where it stopped. `--model claude-haiku-5-5` takes the cheaper model.

**Your own company.** 12 annual reports of 9 companies are included. For any other, open the 10-K on [sec.gov](https://www.sec.gov/search-filings), save the page source as a file, and add it:

```bash
veriledger add saved-10-k.htm
veriledger filings
```

The cover page inside the filing says whose it is and for which year. A file that isn't a complete 10-K is refused.

## The tests

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

The tests use no model and no network.
