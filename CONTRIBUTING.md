# Contributing

```
python3 -m unittest discover tests
claude plugin validate --strict .
```

- Standard library only, Python 3.9 or later. No packages to install.
- Every number comes from the tool and has a test with a value worked out by hand. Skills explain numbers; they do not calculate them.
- Tests use made-up prices and no network. Do not add exchange data to the repo, not even a sample.
- Missing data stays missing. Do not fill it in.
- No code that can place, change or cancel an order.
- The "Rules for every answer" block must be the same in all 18 skills. A test checks it.
- Charge rates live in `scripts/rates.json` with the date they apply from. Add a new entry rather than changing an old one.
