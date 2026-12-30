<p align="center">
  <a href="https://yashk3105.github.io/veriledger/">
    <picture>
      <source media="(max-width: 600px)" srcset="./docs/images/hero-phone.svg">
      <img alt="VeriLedger, for finance, audit and research teams. Every figure in your report, checked against the source before you sign. In a test with 173 figures in two drafts, all 41 wrong figures were caught and none was passed as right. Try it live." src="./docs/images/hero.svg" width="840">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://yashk3105.github.io/veriledger/"><strong>Try it live: change a number and see it caught</strong></a>
</p>

<p align="center">
  <a href="https://github.com/yashk3105/veriledger/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/yashk3105/veriledger/actions/workflows/tests.yml/badge.svg"></a>
</p>

**For finance, audit and research teams that sign off on figures.** A wrong number in a report looks just like a right one. VeriLedger checks every figure of a draft against the company's annual report and gives a proof for each: the line in the filing and the sum.

- **As accurate as a strong AI reviewer.** An AI reviewer reads the draft and the filings.
- **Skips nothing.** Code finds and counts every figure.
- **A proof for each figure.** Code looks up each quote word for word and does each sum again.

**The evidence.** Two test drafts hold 173 figures. All 41 wrong ones were caught, and none was passed as right. The key was fixed beforehand. The drafts are invented; the filings are real SEC annual reports. [How it was tested](./docs/EVIDENCE.md)

This is my personal project. It isn't connected to, sponsored by or endorsed by any employer, past or present.

## For engineers

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e .
veriledger check samples/results-summary.docx
```

- [Run it, and add your own company](./docs/USING.md)
- [How it works](./docs/HOW-IT-WORKS.md)
- [The test and its results](./docs/EVIDENCE.md)

| Folder | Content |
| --- | --- |
| `src/veriledger` | The program |
| `data/snapshot` | 12 annual reports, each with its address and SHA-256 |
| `samples` | Two short drafts with mistakes, their key and the finished pages |
| `evals` | Two long drafts with 173 figures, their key and the program that compares |
| `docs` | The live page and these guides |
| `tests` | The tests, which use no model and no network |
