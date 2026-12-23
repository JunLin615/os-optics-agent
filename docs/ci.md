# CI: what runs, what it may cost, and when to change it

This page is the CI policy of this repository, for people and for coding agents. The workflows implement it; when the two disagree, fix one of them in the same pull request.

## What a pull request runs

`ci` starts for every pull request and every push to `main`; it has no `paths` filter. [`tools/ci_select.py`](../tools/ci_select.py) reads the changed paths (the pull request's merge commit against its base) and picks one of three scopes:

| Scope | Changed paths | Linux | Windows |
| --- | --- | --- | --- |
| docs | Only `docs/**/*.md` and `README.md` | The docs job: `check-lock`, `docs --check`, `render_instructions.py --check`, and the tests that read the README and the guides, without the engine | Nothing |
| full | Anything the distribution ships or builds from, or every test shares: `versions.lock.json`, `tools/oso_bundle.py`, `tools/oso_smoke.py`, `packaging/` (except the launcher), `.github/`, `.gitattributes`, `.gitignore`, `workspace/requirements.txt`, `tests/conftest.py`, `tests/fixtures/`, `LICENSE` and `THIRD_PARTY_NOTICES.md` (every archive ships them), the selector itself; a path no rule names; a change that cannot be read | Every test | Every test |
| normal | Anything else: `workspace/`, `benchmarks/`, `templates/`, the launcher, the other tools (`tools/runtime_trials/` included), test files | Every test | Every test except the long numerical ones (`test_c2_scorer`, `test_c2_contracts`, `test_verify`, `test_design_binding_scripts`, `test_schemas`), which run there too when a file they exercise (`benchmarks/`, `workspace/`, the scoring tools) or the test itself changed |

Prose that ships or that a generated file comes from (`workspace/*.md`, `benchmarks/README.md`, `templates/`, `LICENSE`, `THIRD_PARTY_NOTICES.md`) is not docs. The docs job's checks cover the README and the guides; nothing under `docs/` ships. Deleted files and both names of a renamed file count as changed. A push to `main` runs the full scope, and so does a checkout that is not a merge commit (its base is unknown). To see the choice for your branch before pushing:

```sh
git fetch origin && python tools/ci_select.py      # committed changes against origin/main
```

Windows always runs, outside the docs scope, the tests of what differs there: line endings (`launch.cmd`, generated files), paths, the launcher's start, packaging, the bundle layout and `sitecustomize`, the offline smoke of a clean install, the starter scripts (`test_scripts`), the templates, and the runtime trials (`test_runtime_trials_*`, which caught a Windows line-ending fault). Locks and distribution changes always run both platforms in full.

Tests run in parallel, one worker per CPU (`pytest -n auto`, pytest-xdist). A test that shares state between test functions through anything but its own `tmp_path` breaks that; give it its own folder or port.

The docs scope still waits for the sources job while the lock builds a package from git (its condition is the lock's alone), about a minute. The job **ci result** is the result. It fails when the plan failed, and when a chosen job failed, was cancelled, was skipped or is missing, or a job ran that the plan did not choose. If branch protection is ever turned on, require that job.

`distribution` does not run on pull requests. It builds, smoke-tests and packages on a version tag or when started by hand ([install](install.md)).

## Budget

| | Target |
| --- | --- |
| Runner minutes of one ordinary pull request revision, median | 12 |
| First result to last result of an ordinary revision, queues included | 5 min median, 10 min P90 |
| Prose only | 2 min |

These are targets for designing CI. They are never a timeout, a merge check, or a reason to drop coverage.

Before this policy, every revision ran the whole suite serially on Linux and Windows: about 31 runner minutes and 19 minutes to the last result (median of about 40 runs in December 2026), the Windows job alone about 14 minutes. Most pull requests here change `versions.lock.json` or `tools/oso_bundle.py`, so most run the full scope; parallel workers, not selection, are what make that affordable. Measured numbers for the new workflow are in the pull request that introduced it; replace them here once there are ten samples of a kind.

## Changing CI

- **A new test file** needs nothing: it runs on both platforms. If it is long and numerical and platform-neutral, add it to `LONG` in `tools/ci_select.py` with the paths it exercises.
- **A new top-level folder or file type** runs everything until a rule names it. Add it to `KNOWN` (normal) or `FULL` (shipped or shared).
- **A new job or a longer one**: say in the pull request what it catches that nothing else does, when it runs, its runner minutes per run and per week, and what it replaces. Prefer removing repeated work to adding jobs.
- **Moving a check off pull requests**: name the run that still executes it.
- Keep jobs read-only and without secrets on pull requests.
- A change to the workflow or to the selector runs the full scope.

## Measuring, and reacting to drift

Use the existing Actions records; add no job to measure CI.

- **Time to result**: from the run being created to its last job finishing. Take first attempts that succeeded; report the median, the nearest-rank P90 and the number of samples.
- **Runner minutes**: the sum of all job durations of the run. These are not billed minutes.
- Report docs, normal, full and push runs separately.

```sh
gh api 'repos/{owner}/{repo}/actions/runs/<id>/jobs' \
  --jq '[.jobs[] | select(.completed_at and .conclusion != "skipped") | (.completed_at|fromdate) - (.started_at|fromdate)] | add / 60'
```

Look at the numbers at each release and whenever the P90 is over target for two weeks in a row. A failure on `main` that a pull request's Windows subset did not run is a selection miss: add the path to the rules, or the test to the Windows subset.
