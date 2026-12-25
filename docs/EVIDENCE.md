# How well VeriLedger works

[Back to the project](../README.md) · [Use it](./USING.md) · [How it works](./HOW-IT-WORKS.md)

Two long drafts, a credit note and a peer workbook, hold 173 figures about the included filings: 114 are right, 41 are wrong on purpose, and 18 can't be settled from the filings. The key was fixed before the program saw the drafts. An earlier version met them unseen, three times with the stronger AI reviewer, and handled all 173 each time. The table shows the final version, checked again on the same drafts.

| 173 figures | Handled correctly | Wrong figure passed as right |
| --- | --- | --- |
| VeriLedger with the stronger AI reviewer | 173 | 0 |
| VeriLedger with the cheaper AI reviewer | 172 | 0 |

"Handled correctly" means: a right figure is passed, a wrong one is caught, and one that no filing settles goes to a person.

**What the program adds.** A strong AI reviewer reads well by itself: alone, it reached the same result in three runs. What it can't give is the proof. Here 150 of 155 settled answers of its run rest on a sum that the program did again; the others are marked for a reader. With the cheaper AI reviewer there is a second gain: alone, it handled 172, 164 and 171 of the 173 in three runs, and once it left out a whole table without saying so. Under the program, no figure goes missing.

The finished checks are in `evals/results`, and one command compares them with the key:

```bash
python evals/score.py evals/results/claude-sonnet-5-6
```
