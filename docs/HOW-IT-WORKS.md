# How VeriLedger works

[Back to the project](../README.md) · [Use it](./USING.md) · [The test and its results](./EVIDENCE.md)

```text
  Draft                              Annual reports
    |                                      |
    v                                      v
  CODE finds and numbers every figure
    |
    v
  THE AI REVIEWER reads the draft and the filings, and answers for each number:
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
- **The AI reviewer sees one folder** with the draft and the filings. It has no web, no other files, and none of your settings or keys.
- **Amounts are exact decimals.** Sums are read by a small parser that knows only arithmetic.
