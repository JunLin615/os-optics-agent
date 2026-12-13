# Issue 12: proposed improvements to the constitution

> **Proposals only.** This page is not part of the constitution in
> [issue #12](https://github.com/JunLin615/os-optics-agent/issues/12) and changes nothing in it. The
> constitution stays as written; these are points noticed while implementing it, for the owner to accept, change
> or reject.

Each proposal names the principle, what came up in the implementation, and a suggested wording or decision.

## 1. Say how strong "permission isolation" has to be (principle 1)

Implementation: the Kit cannot enforce anything; the OS Optics Agent presets remove file editing and delegation
from staff, but a runtime preset is not a security sandbox (staff keep the shell to run read-only Kit commands, and
Host-level tools such as the team task board remain).

Proposal: state that isolation is best-effort by host, name the levels (advisory brief only; tool-level preset;
sandboxed process), and require a review to record which level it ran under, so a reader knows how independent it
was.

## 2. Define "near-blank" for the mission review (principle 15)

Implementation: stage one gets the user's requirement verbatim, user-confirmed changes and explicit external
constraints, branch heads without metrics or commit messages, and pointers to raw results. The lead's `--focus` is
held until stage two, because a focus question carries the lead's framing.

Proposal: spell out that "near-blank" means no team interpretation, yet always includes the user's own words and
confirmed constraints; and say whether the lead may pose a question at stage one (the implementation says no).

## 3. Facts need evidence a reader can re-open (principle 7)

Implementation: a `fact` entry is refused without `--evidence REF` (a node, run or file); anything else is a
`view`.

Proposal: make that the constitution's definition: a fact cites reproducible evidence; an unsupported statement is
a view, however confident.

## 4. Handoff notes versus "no fact chain via summaries" (principles 7, 10, 11)

Implementation: a commander that runs out of room writes a handoff note that its successor's brief includes. A
handoff note is a summary.

Proposal: allow handoff notes for orientation only: they should cite nodes, runs and ledger entries, and the
successor should take facts from the ledger and the design tree, not from the note.

## 5. Make "never fully stop" observable without a quota (principle 12)

Implementation: `team status` reports commits since the newest route and branches without a route, as
observations, with no thresholds; stopped routes are labelled "not proof of infeasibility".

Proposal: say that the minimum investment can be as small as a periodic reconsideration recorded in the team
record, so the principle is checkable without turning it into a quota.

## 6. Who owns the helper budget (principles 4, 6, 11)

Implementation: the runtime caps active helpers per session tree (8) and the Agent allows three levels of
delegation. The constitution does not mention such limits.

Proposal: state that the lead owns the concurrency and depth budget and delegates a share with each mandate; a
secretary manages instances only within that share.

## 7. Retiring private knowledge keeps its record (principle 14)

Implementation: private skills are created, promoted (task to project to user) and never published; a private
skill never shadows a public OS Optics skill name.

Proposal: say that retiring a method marks it retired with the reason and the counterexample, rather than
deleting it, so a later team can see why it was dropped; and that a public skill wins a name clash unless the user
explicitly chooses otherwise.

## 8. Raw record access for every role but stage-one reviewers (principle 9)

Implementation: every role can read the ledger and the design tree directly; only stage-one reviewers are asked
not to read `.os-optics/team/` before their first judgement.

Proposal: state this as the rule that prevents an information monopoly: secretaries organize, but no role depends
on a secretary's summary to reach the record.
