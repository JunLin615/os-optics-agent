# Instructions for repository developers

See [CI on demand](docs/ci.md) for development and review guidance.

## Developer authority

Within the assigned scope, owner-authorized Developers decide architecture, refactoring,
algorithms, interfaces and implementation. Make these decisions in the focused PR.
Uncertainty, implementation difficulty and possible compatibility costs do not require
owner approval. Escalate decisions outside the assignment or expressly reserved to the owner.

**Technical versions belong to Developers.** Introduce, change or retire versions for
schemas, file formats, serialization, protocols, APIs, numerical models, caches and
migrations as needed. A new field, diagnostic code or enum value can be merged in the
same PR as its format change. Do not wait for a release or an existing version bump.
Evolve unpublished formats freely. For published data, prefer to keep older projects
readable or provide a practical migration. Older software need not read new files.
Preserve user data, frozen evaluations and recorded evidence. No routine compatibility
matrix or historical version survey is required.

**Release versions belong to authorized Publishers.** Leave product and package
release numbers, release tags, release pins and publication to them. Changes to
licensing, governance or production require separate authority.

Developers may merge their own focused PRs when Git permits. Checks and independent
review are optional unless explicitly assigned. Advisory CI may be pending, skipped
or failing. Report known failures and respect actual protections, assignment limits
and external contributor review rules.

## GitHub issues

When choosing maintenance work automatically, skip issues labeled `deferred` and any scope
explicitly deferred in a linked issue. Leave that work, its dependencies and any prototype
branches untouched until the stated condition is met and the deferral is lifted. A draft,
prerelease, tag or merged release PR does not count as a published stable release.

Owner-authorized Developers may create, update, comment on, close and reopen GitHub issues
within their assignment without further approval. Never delete issues.

- For a full fix, prefer `Closes #123` in the PR description so the issue closes on merge
  into `main`. Developers may also close resolved issues directly, including earlier fixes.
- For partial work, use `Refs #123`, record what remains and keep the issue open.
  Reopen an issue if the problem persists or returns.
- Close duplicates with a link to the issue that tracks the work. Briefly explain why
  an obsolete issue no longer applies.
