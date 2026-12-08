---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
disable-model-invocation: true
---

Implement the work described by the user in the spec or tickets.

Use /tdd where possible, at pre-agreed seams.

Run typechecking regularly, single test files regularly, and the full test suite once at the end.

Return a short plain-text report with changes and verification results; Root arranges independent review by a Reviewer child.

Commit your work to the current branch only when the user explicitly requests it.
