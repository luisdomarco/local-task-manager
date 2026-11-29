---
fileClass: Ticket Initiative
id: 56                             # its number, drawn INI-<n>, assigned by the capability
aliases: []                            # its ids from before short ids: [ACME-INI-001]
name: "support-triage-with-agents"
initiative_kind: system                # product · system · simple — only widens (tm/structures/kinds.py)
project: "[[00 Internal Tools]]"
status_ticket: "4. InProgress"         # only via tickets_move
status_log: [{"date": "2026-11-09", "from": "1. Backlog", "to": "2. ToDo", "by": "owner"}, {"date": "2026-11-09", "from": "2. ToDo", "to": "4. InProgress", "by": "rule"}] # [{date, from, to, by}] — written by the capability
priority: P1                           # P0 · P1 · P2 · P3
size: M                                # S · M · L
regime: standard                       # standard (reviewer) · critical (judge with sealed oracle); goes up, never down
area: ""                               # one of the project's `areas`
objective: ""                          # the observable end state that allows this initiative to close
premise: verified                      # unverified · verified · reframed · refuted
premise_verified: "2026-11-06 @ 4f2a9c1; first replies take 31 hours on average; 70% are one of six answers (helpdesk export)" # "<date> @ <sha>; what was measured"
prd: ""                                # "[[PRD-<n> …]]" (product, optional)
plan: ""                               # "[[PLN-<n> …]]" — the approach, when it needs one; each story may have its own
origin: ""                             # "[[SUP-<n> …]]" if promoted
depends_on: []
related_analyses: []
related_errors: []
related_learnings: []
on_hold: {}                            # {by, why, resume_when}
discard_reason: ""
url: ""
tags: ["ai", "support"]
creation_date: 2026-11-09
updated_date: 2026-11-09
goal: "[[GOL-29 Answer every customer within a day]]"
goal_order: 1
sidebar: false
---

# INI-56 — Support triage with agents

## Goal

An agent reads every new ticket, sets its level and drafts the first reply; a person sends it.

> [!owner] Frozen at 2. ToDo
> The agent may draft these sections; the owner approves them. After approval nobody edits them. A replan
> (4 → 2) unfreezes them and needs approval again.

## Objective

What is true when this closes, in observable terms. Why it matters now.

## Premise

The belief this initiative rests on, and how it was verified (`premise_verified`). If the premise is
refuted during diagnosis, stop: the initiative is reframed or discarded.

## Boundaries

### Always

- 

### Never

- 

### Out of scope

What looks related and is not touched here, and where it is recorded instead.

---

> [!agent] Agent-owned
> Appended to, never rewritten.

## Prior context

What was read before planning: earlier initiatives in the same area, learnings, analyses. Treat them as
claims to verify, not as facts.

## Critical diagnosis

Every claim (from the request or from prior context) is a hypothesis to challenge.

| Claim | Verdict | Source | Quantified impact |
| --- | --- | --- | --- |
| … | ✅ / 🟡 / 🔴 / ⚪ | file:line, command output, or live data | … |

Legend: ✅ confirmed · 🟡 partial · 🔴 refuted · ⚪ unverifiable (say why).

## Stories

What gets delivered, one story each, in order (`STY-<n>`, linked by their `initiative:`). The initiative
starts with the first story and closes with the last.

## Workflow follow-up

What can only happen after closing, as plain bullets. Each one becomes a ticket before 6. Done.

- 

## Related

- 
