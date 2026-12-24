# find_combi
application to find combinations of numbers from a dataset that sum up to a target value.

## Version 3

Run `python find_combi_v3.py` (Python 3.10 or newer), or use the Windows build
`find_combi_v3-windows` from the "Build Windows app" run on the Actions tab.

Version 3 follows the same rules as Version 2 and gives the same answers. Its search
is new, for longer lists and larger amounts: about 10 targets with 200 to 300 smaller
values of up to 100 million are what it was tuned for. The time limit starts at 5 minutes.

- Paste targets on the left and smaller values on the right, one per line. Decimals work.
- Each smaller value is used at most once. A smaller value equal to a target is
  matched first. The other targets are then handled from top to bottom, and each uses
  the smaller values nearest the top of the list that can add up to it.
- Negative numbers count as positive unless "Treat negative numbers as negative" is ticked.
- With many smaller values, a total can often be reached in several ways by coincidence.
  Check that a match makes sense, above all when it uses many numbers.
- Every sum shown is exact. When the amounts are very large and spread out (many values
  in the tens of millions with decimals), proving that a group is the one nearest the
  top can take longer than the time limit. The window then says for how many targets
  that is the case. A longer time limit proves more of them.
- `pip install numpy` is optional and makes large searches several times quicker.
  The Windows build includes it.

Run the tests with `python -m unittest`. Version 2 is still in `find_combi_v2.py`
(engine: `combi_engine.py`) and Version 1 in `find_combi_prod.py`.
