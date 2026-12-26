# CI on demand

Choose any useful checks, including none. An authorized Developer can merge their own focused PR
when Git can combine the branches. Resolve actual conflicts. A moving base alone requires no update,
review or rerun. Report known failures honestly. Fix new defects that prevent the requested result
and file useful follow-ups separately. Finish at the confirmed merge without waiting on CI.
External contributions retain maintainer review. Publication needs separate authorization.

Owner-authorized Developers can [decide architecture and technical versions](../AGENTS.md#developer-authority)
and [manage issues within their assignment](../AGENTS.md#github-issues) without further approval.
Release numbering and publication require separate authorization.

Request a run in Actions by choosing a workflow and the branch to check. For example,
`gh workflow run ci.yml --ref my-branch` checks that ref once the workflow is available on
the default branch. The result is advisory. Use heavy suites for owner-requested inspections
and release qualification. Reuse relevant evidence and run focused examples locally as needed.

## What a pull request runs

Pull requests and merges start no bundle checks. A manual run checks the selected bundle on Linux and Windows. It uses the recorded bundle inputs and exercises the full suite. Use the local selector to explore smaller scopes.

```sh
git fetch origin && python tools/ci_select.py      # committed changes against origin/main
```

## Budget

Routine CI costs zero runner minutes. Keep large platform runs on demand.

## Changing CI

Keep release packaging separate. A failure should identify the affected bundle or platform.

## Measuring, and reacting to drift

[Earlier CI measurements and selection rules](https://github.com/JunLin615/os-optics-agent/blob/16e0c6bc80928af03cd6e9d7ab6a240c72ee6844/docs/ci.md) are available for reference.
