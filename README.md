# test-impact-analysis

Runs only the pytest tests that a code change can affect. When the effect is not certain, it runs everything.
And it measures how often that choice would have missed a bug.

```bash
pip install -r requirements.txt
python tia.py record --source mypackage   # full run, saves which test executes which function
# ...edit the code...
python tia.py select                      # what would run, and why
python tia.py run                         # run it
```

| Change since the recorded commit | What runs |
|---|---|
| Body of a function | Tests that executed it, plus tests with no recorded coverage |
| Test file | The whole file |
| Comment, layout, `.md` | Nothing |
| Constant, signature, decorator, new function, anything run at import | Everything |
| Function used while setting up or tearing down a test | Everything |
| Config, dependency, template, file outside the package, missing map | Everything |

Functions are compared by syntax tree, so moved lines and comments do not matter.

## Is the selection safe?
`evaluate.py` injects small bugs one at a time in a temporary clone (flipped comparison, `+` for `-`, `and` for `or`,
`True` for `False`), runs the full suite, then the selection, and compares.

On [Qistas](https://github.com/Chaams/qistas) at commit `7d16025` (118 tests, seed 1, Windows, 2 December 2026):

| | |
|---|---|
| Bugs injected | 60, out of 175 possible |
| Detected by the full suite | 40 |
| Detected by the selection | 40, none missed |
| Tests run by the selection, on average | 15.2 % |

How to read it: 40 out of 40 is a small sample. The real miss rate could still be around 7 % (rule of three, 95 %).
The 20 other bugs escaped the full suite too, which says something about the suite, not about the selection.
The share counts tests, not seconds. CI repeats this measure on every push.

The first measure I got was 60 out of 60, and it was wrong: another program held the port that one Qistas test needs,
so that test failed every time. The script now runs the suite once more at the end, without any bug, and refuses to
give a figure if it fails.

## Known limits
- Code run in a subprocess or on a remote server is not traced. Tests with no coverage at all are always kept; a test
  that does both can be missed.
- A function whose result is cached is recorded only for the first test that calls it.
- Changes in data files read by the tests run everything, which is safe and slow.
- The map belongs to one commit. Record it again on the main branch, for example every night.
- Python and pytest only, and tests named `test_*.py` or `*_test.py`.

`pytest` runs the tests (about one minute, they create real Git repositories).
