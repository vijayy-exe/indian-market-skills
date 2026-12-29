# Contributing

```
python3 -m unittest discover tests
claude plugin validate --strict .
```

To check what Claude answers, run `python3 dev/ask.py --out /tmp/answers`. It asks the 111 questions in `evals/questions.py`, compares each answer with the tool's own figure, and uses your Claude plan. It needs a connected Upstox account. Your own holdings are not touched. Read the answers too: a pass only means the key facts are there.

- Standard library only, Python 3.9 or later. No packages to install.
- Every number comes from the tool and has a test with a value worked out by hand. Skills explain numbers; they do not calculate them.
- Tests use made-up prices and no network. Do not add exchange data to the repo, not even a sample.
- Missing data stays missing. Do not fill it in.
- Prices come only from the user's own Upstox account. Nothing is downloaded from NSE or BSE; a test checks this.
- No code that can place, change or cancel an order.
- The "Rules for every answer" block must be the same in all 20 skills. Skill files are written by `python3 dev/build_skills.py`; edit the text there. Tests check both.
- Charge rates live in `scripts/rates.json` with the date they apply from. Add a new entry rather than changing an old one.
