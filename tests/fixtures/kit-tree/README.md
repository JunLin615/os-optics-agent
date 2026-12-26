# Kit design-tree answers (recorded shape)

The three documents the C2 scorer reads from the Kit (`benchmarks/oseval/common.py`, `kit_tree`), shaped exactly as
os-optics-kit 0.10.0 (tag `v0.10.0`, commit `bc7960325abf353b9c77b7ff97a5f8f5a58f4d5c`) writes them:

- `schema-tree.json`: `os-optics-kit node schema tree` (the tree store's VERSION schema).
- `requirement-list.json`: `os-optics-kit requirement list` (`requirement_tool.list_requirements`).
- `node-log.json`: `os-optics-kit node log --all` (`tree.api.log`): children before parents, newest first.

The ids and hashes are synthetic. `tests/test_c2_scorer.py` uses them without the Kit, and where CI has the Kit it
checks that a real `node log --all` entry has exactly the fields of these entries, so the recording stays the Kit's.
