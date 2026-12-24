# find_combi
application to find combinations of numbers from a dataset that sum up to a target value.

## Version 2

Run `python find_combi_v2.py` (Python 3.10 or newer, no extra packages), or use the
Windows build from the "Build Windows app" run on the Actions tab.

- Paste targets on the left and smaller values on the right, one per line. Decimals work.
- Each smaller value is used at most once. Groups with fewer numbers are tried first.
- Negative numbers count as positive unless "Treat negative numbers as negative" is ticked.
- With many smaller values, a total can often be reached in several ways by coincidence.
  Check that a match makes sense, above all when it uses many numbers.

Run the tests with `python -m unittest`. Version 1 is still in `find_combi_prod.py`.
