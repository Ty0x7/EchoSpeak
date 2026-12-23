# Release gates for 12.0.0

12.0.0 is meant to be the finished product: EchoSpeak (the harness), Echo Labs (the private development
application), EchoBench (the benchmark) and Echo Research (the research section of the website) connected, and
launched as a real announcement. It ships when every gate below is met, not on a date.

A gate is **met** only with evidence at level V2 or better (checked after the final change), and gate 5 needs V4
(confirmed by the owner). The owner decides each gate. An engineering agent reports status and never marks a gate
met.

This document sets the gates. It does not start work toward them.

## The gates

| # | Gate | How it is checked | Status, 12 December 2026 |
|---|---|---|---|
| 1 | **No open trust or security bugs.** A trust bug is any case where Echo says something it can't back, acts without the approval it needs, or can damage the user's files or data. | The open issue lists of both repositories hold no such issue, and the session-end issue sweep says so. | **Not met.** Three open. #207 (with no Documents folder, chat's default file root is the whole home folder): fix proposed in PR #300, not merged. #292 (after a Deny, a reply can offer the denied action again in a sentence): fix proposed in PR #301, not merged. #302 (after a denied read, a question card can offer the same read again), found on 12 December: no fix yet. Three Echo Labs security items have no plan (echo-labs #13, #14, #19). |
| 2 | **Every claim on the website links to evidence.** The rule in the publishing rules (`docs/publishing.md`, PR #295): every number on any page links to a committed file that contains it. | An audit of every page, repeated on the release candidate. | **Not met.** The five research posts were audited on 12 December: four statements had no recorded measurement, two rates were recorded only on an unmerged branch, and the November raw runs are no longer on the research machine. Corrections are proposed in PR #294. The home page, the docs pages and the showcases have **not been audited.** |
| 3 | **Echo Labs has run several full sessions from the dashboard without the owner pasting prompts.** | At least **5** sessions, each started from the dashboard, each ending with a receipt and an issue sweep, with at least one that changed code and passed independent evaluation. | **Not met: 0 sessions.** One dry run exists. Every session so far, this one included, began with a pasted prompt. A full fix-loop session on an issue has not been run. |
| 4 | **EchoBench has enough tasks and models to be worth publishing.** Proposed numbers below. | The published table can be rebuilt from kept raw runs. | **Not met.** EchoBench today is a 10-task feature check. The harness has 59 scored tasks, with full two-model results from November that can no longer be re-scored. Qwen4-35B-A3B has never run the 59. |
| 5 | **The owner has used the release candidate himself for a set period and signed off.** Proposed: **7 days** of ordinary use, with a signed decision at the end. | A signed owner decision in Echo Labs naming the candidate's revision. | **Not started.** No release candidate exists. |

### Status update, 15 December 2026

Reported by the engineering session from the issue sweep; the owner decides every gate. Gates 2 to 5 are unchanged since 12 December.

- **Gate 1: not met. Four open.**
  - The three listed above are closed: #207, #292 and #302, on 13 December.
  - Open trust or security issues today:
    - #314: a quarantined reader's digest can repeat a planted URL; design choice C1-03 is with the owner.
    - #350: the reader flags requests between people (parked).
    - #357: Rule of Two gaps.
    - #368: test and lab backends could read the owner's Claude Code and Codex session logs; fix in PR #369, awaiting the owner.
  - #356 (after a Deny, the final reply could still claim the denied download) was fixed by PR #370 on main, not yet installed.
  - echo-labs #13, #14 and #19 are still open with no plan.
- **Gate 6 (proposed): not met.**
  - The 21 campaign raw runs that sat only inside worktrees now have two copies (working copy and second disk, checksums match).
  - The campaign's evidence folder is compared file by file with its second copy (`tools/evidence-sync.sh` in the campaign folder writes `EVIDENCE-CHECK.txt`; on 15 December at 01:28 every one of the 4,173 working-copy files matched its second copy).
  - A restore has not been tested, and older sessions' evidence has not been re-checked.

### Proposed numbers for gate 4

| Measure | Proposed | Today |
|---|---|---|
| Scored tasks | at least **60**, with at least 8 in each of six categories: coding, debugging, research, tool use, planning, reviewing | 59 harness tasks, not sorted into these categories |
| Held-out tasks (never looked at while changing anything) | at least **20** of the 60 | held-out tasks exist; the count per category is not measured |
| Local models with full results | at least **3**: Qwen4-35B-A3B, Ternary Bonsai 2.5 27B, Gemma 4 12B (owner decision, 22 December 2026) | 1 with full results (Bonsai, November, raw runs gone); Qwen4 has development-set results only; none recorded here for Gemma |
| Runs per task per model | **2**, with the spread shown, and ties broken by more tasks (owner decision, 17 December 2026) | 2 in the November comparison |
| Blind review of the scorer | at least **10%** of runs, and every run the scorer and a model judge disagree on | 44 runs reviewed once, on 12 December |
| Raw runs | kept, with a verified second copy, so every published number can be re-scored | kept from 11 December on; one copy |

Cloud models build and review. The local models are the test subjects, and only they appear in the table.

## Gates I recommend adding

| # | Proposed gate | Reason |
|---|---|---|
| 6 | **Evidence is kept and backed up.** Raw runs behind every published number exist in two places, and a restore has been tested. | The raw runs behind every November result disappeared between 1 and 11 December, and that was first reported on 12 December. Gates 2 and 4 cannot stay met without this. |
| 7 | **A clean install and an update both work on a machine that is not the development workstation,** and the rollback works. The launch page states which platforms are supported. | Every install so far was on one workstation by the agent that built it. The Windows updater issue (#146) is parked for lack of a Windows machine, so the launch must either cover it or say Linux only. **Owner decision, 15 December 2026 (card C1-15): Linux local installs only until 12.0.0; no GitHub releases are published before then** (the newest published release stays v11.12.0, so the Windows updater keeps offering 11.12.0). |
| 8 | **User data survives the upgrade.** Chats, projects, memory, settings and agents from the previous version open in 12.0.0, checked by a backup, an upgrade and a restore on a copy. | A major version is where data formats change. The workflow already requires the backup; the gate makes the check part of the release. |
| 9 | **Approvals for the release are signed.** The merge, build, install and publish decisions for 12.0.0 are signed owner decisions, not text read from a prompt. | The signing key exists since 12 December but no decision has yet been taken with it. A launch that says the owner approves every risky step should itself be approved that way. |

## What is not a gate

New features. If a gate is missed, the answer is to fix or to move the date, not to narrow the gate.

**Nothing new goes into 12.0.0 without something coming out.** A feature enters 12.0.0 only by becoming an On entry in the [feature register](feature-register.md), and only when an On entry already counted toward 12.0.0 is removed from its scope at the same time; the register records both. Shelf items are not progress toward any gate.
