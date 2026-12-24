<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="./images/hero-phone.svg">
    <img alt="VeriLedger checks every figure of a draft against the annual report. The draft says operating income was $128.5 billion. That is wrong: the filing gives $155.2 billion. In a test with 173 figures, 41 of 41 wrong figures were caught, and none was passed as right." src="./images/hero.svg" width="840">
  </picture>
</p>

<p align="center">
  <a href="https://yashk3105.github.io/veriledger/"><strong>Try it live</strong></a>
  &nbsp;·&nbsp;
  <a href="#the-problem">The problem</a>
  &nbsp;·&nbsp;
  <a href="#how-well-it-works">How well it works</a>
  &nbsp;·&nbsp;
  <a href="#try-it">Run it</a>
  &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a>
</p>

**For finance, audit and research teams that sign off on figures: check every figure of a draft against the company's annual report before it goes out, and get a proof for each one that a second person can confirm in seconds.**

**[Try to get a wrong figure past it](https://yashk3105.github.io/veriledger/):** change any number in a draft, and see the line of the annual report and the sum that catch it.

This is my personal project. It isn't connected to, sponsored by or endorsed by any employer, past or present.

## The problem

A figure can stand in a board paper, look right, and still be wrong: last year's column, millions read as billions, an adjustment left out. Whoever signs has to find the line in a 200-page filing and do the sum again, for every figure, every time the draft changes.

An AI model can do that reading. But it hands you a list of answers, and you still have to trust it: was every figure looked at, and is each answer true?

VeriLedger closes that gap. **Claude reads, and a program proves.** Every figure is found and counted by code, so none is skipped in silence. Every quote is looked up in the filing word for word, and every sum is done again. What can't be proven is never shown as settled.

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

## How well it works

Two long drafts, a credit note and a peer workbook, hold 173 figures about the included filings: 114 are right, 41 are wrong on purpose, and 18 can't be settled from the filings. The key was fixed before the program saw the drafts. An earlier version met them unseen, three times with Claude Sonnet, and handled all 173 each time. The table shows the final version, checked again on the same drafts.

| 173 figures | Handled correctly | Wrong figure passed as right |
| --- | --- | --- |
| VeriLedger with Claude Sonnet 5.6 | 173 | 0 |
| VeriLedger with Claude Haiku 5.5 | 172 | 0 |

"Handled correctly" means: a right figure is passed, a wrong one is caught, and one that no filing settles goes to a person.

**What the program adds.** A strong model reads well by itself: Claude Sonnet alone reached the same result in three runs. What it can't give is the proof. Here 150 of 155 settled answers of the Sonnet run rest on a sum that the program did again; the others are marked for a reader. With the cheaper Claude Haiku there is a second gain: alone, it handled 172, 164 and 171 of the 173 in three runs, and once it left out a whole table without saying so. Under the program, no figure goes missing.

The finished checks are in `evals/results`, and one command compares them with the key:

```bash
python evals/score.py evals/results/claude-sonnet-5-6
```

## Try it

You need macOS or Linux, Python 3.11 or newer, and the [`claude`](https://claude.com/claude-code) program with a login.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
veriledger check samples/results-summary.docx
```

Before it starts, it says how many calls it needs and what is sent to Claude, and asks. Ctrl-C stops it, and the same command goes on where it stopped. `--model claude-haiku-5-5` takes the cheaper model.

**Your own company.** 12 annual reports of 9 companies are included. For any other, open the 10-K on [sec.gov](https://www.sec.gov/search-filings), save the page source as a file, and add it:

```bash
veriledger add saved-10-k.htm
veriledger filings
```

The cover page inside the filing says whose it is and for which year. A file that isn't a complete 10-K is refused.

## How it works

```text
  Draft                              Annual reports
    |                                      |
    v                                      v
  CODE finds and numbers every figure
    |
    v
  CLAUDE reads the draft and the filings, and answers for each number:
         right or wrong, which lines, which sum
    |
    v
  CODE proves each answer
         Does the quote stand in the filing, word for word?
         Does the number stand in the quote?
         Does the sum, done again, give what the answer says?
    |
    |-- all of it holds -----------> right, or wrong with the correction
    |-- a doubt is left -----------> "looks right" or "looks wrong", with one question for you
    '-- the filings don't say -----> a person decides
```

- **An answer whose proof fails goes back once**, with what was wrong about the proof, but without the value that was expected. So the model can't bend a sum to fit.
- **Claude sees one folder** with the draft and the filings. It has no web, no other files, and none of your settings or keys.
- **Amounts are exact decimals.** Sums are read by a small parser that knows only arithmetic.

## What is in the repository

| Folder | Content |
| --- | --- |
| `src/veriledger` | The program |
| `data/snapshot` | 12 annual reports, each with its address and SHA-256 |
| `samples` | Two short drafts with mistakes, their key and the finished pages |
| `evals` | Two long drafts with 173 figures, their key and the program that compares |
| `docs` | The live page |
| `tests` | The tests |

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

The tests use no model and no network.
