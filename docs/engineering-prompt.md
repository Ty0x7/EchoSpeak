# EchoSpeak Evidence-Driven Engineering Cycle

**Discover → Research → Reproduce → Issue → Implement → Verify → Compare → PR → Acceptance → Main → Release or install when required → Preserve → Cleanup → Issue sweep → Continue.**

Claude Code and Codex use this cycle for EchoSpeak development, each with its own tools and approvals. Echo Native applies the same stages inside its execution loop. See the [verified-engineering report](research/verified-engineering.md).

Start substantial work by checking the branch, worktree, Git status and acceptance criteria. Read the latest relevant Claude and Codex session records alongside the code, engineering reports and Obsidian notes. Check which findings still reproduce on the target revision and which fixes have already landed. Choose the loops that answer the open questions. For a small change, the objective and a direct check can fit in one sentence.

## Standing owner decisions (22 December 2026)

1. **Stuck detection, not budget ceilings.** No token, time or step limit may stop the owner's own chats. A turn stops when it has stopped making progress, and says why (`agent/lean/stuck.py`). Test both sides of any change here: a long legitimate task finishes, a stuck one stops. Helpers, automations and limits the owner sets on an agent keep theirs. Spending on paid models is watched separately (`agent/lean/cloud_spend.py`).
2. **Never use the owner's paid cloud models.** Only the owner starts them. Test cloud features with a scripted client.
3. **Test on the local main model only: Qwen4-35B-A3B**, on a lab server, unless the owner names another for that run.
4. **Record research in Obsidian and in Echo Labs** (`docs/research/`): the question, what was measured, the result, its limits, and what was decided.
5. **Finished work is not done again.** A change to compaction must show that work done before it is not repeated after it.
6. **GPU work is batched.** Work that needs a live model or the GPU goes on the owner's one test-session list and waits for a time from the owner.
7. **Local chat models: 12B parameters and up, and only ones that fit the owner's machine** (8 GB graphics card, 16 GB memory). Before any model file is deleted, show the owner every file with its size and wait for a yes. Voice, speech, embedding and other helper models are not part of this.
8. **EchoBench runs three models:** Qwen4-35B-A3B, Bonsai 27B and Gemma 4 12B. It does not run until the owner gives a time.
9. **The busywork check starts by recording only.** For its first week in the installed version it must not warn or stop anything. Its records decide whether it ever may.

## Start an engineering task

Open the EchoSpeak repository in Codex or Claude Code. Give the desired outcome or the GitHub issue, one way to tell whether the work succeeded, and the stopping point. Here are three requests you can use as written.

- **Evidence review:** “Review EchoSpeak issue #121. Start with the saved LT1 trace and the recorded release revision. Tell me what ran, what the verifier counted, and which regression test would catch the difference. Update the issue with evidence.”
- **Scoped fix:** “Work on EchoSpeak issue #121. Reproduce the false negative and add a failing-first test. Verify the fix also rejects commands that only print test-like output. Use one worktree and open a PR with the results. Stop at review.”
- **Bounded campaign:** “Run one local EchoSpeak improvement cycle for issue #122. Compare the saved partial run with a successful one first. Keep the model, context and budgets comparable, and report the outcome on the issue. Use local inference and either a verified subscription driver or a manual fix.”

The engineering agent reads this workflow and checks local notes, run artifacts, existing patches and issues before rerunning anything. A deterministic replay or a targeted test is usually the first check. A live model run is useful when the open question concerns model behavior, tool choice or end-to-end reliability.

```mermaid
flowchart LR
    A[Issue and saved evidence] --> B[Reproduce on a recorded revision]
    B --> C[Scoped change and regression check]
    C --> D[Independent verification]
    D -->|Meets criteria| E[PR and acceptance]
    D -->|Fails or unclear| F[Preserve evidence and follow up]
    E --> G[Main and release status]
```

GitHub holds the task, patch and shareable evidence. Obsidian holds the local timeline and links to the artifacts. A worktree is a separate local checkout for the task. The controller runs isolated evaluations and records each decision. The engineering session uses that evidence to prepare the PR. Merging updates source on `main`. Building, installing and confirming a release are separate recorded actions.

For a controller-assisted effort, use a scoped checkout with the backend environment ready. Use the session directory returned by the controller for review or stop. New runs use `run --issue NUMBER` and explicit bounds. Resume an approved pending fix with `run --resume --session PATH`. Read [the controller operating guide](research/agentic-evaluation.md#11-operating-the-system) for the commands and [the workspace audit](research/workspace-governance.md#follow-up-evidence-inventory) for existing evidence to reuse.

When an existing regression goes red, record the exact failing test ID and reproduce the behavior through the normal entry point. If a fixture skipped registration or current-message authorization, repair the setup and retain the original behavior checks. Record fixture maintenance separately from product fixes and model scores. A bounded model cycle can reach its target while still reporting advisory checks. Preserve those diagnostics with the cycle evidence.

## Thirteen engineering loops

| Loop | When and how to use it |
|---|---|
| 1. Engineering Loop | Define the outcome, research existing behavior, inspect the environment, establish a baseline, adapt from evidence and verify completion. |
| 2. Agent Execution Loop | Understand the next action, select a tool, execute, observe the result and verify whether to continue or stop. |
| 3. Harness Optimization Loop | Establish a baseline, run a real model, capture the trace, judge independently, diagnose the cause, improve the harness and retest under comparable conditions. |
| 4. Verification Ladder | Use the existing V0–V4 evidence levels and independent scoring. Trace a completion claim to the tool result, artifact, rerun or owner acceptance that supports it. |
| 5. Regression Loop | Reproduce the defect, observe a focused test fail, fix the cause, rerun the test and check affected behavior. |
| 6. Architecture Review Loop | Inspect the component and its callers, research alternatives, then decide whether to keep, upgrade, replace or remove it. Verify the decision against its existing responsibilities. |
| 7. Security & Environment Loop | Identify trust boundaries, check permissions and isolation, exercise the relevant allowed and denied paths, and verify that any fix preserves approvals and sandbox boundaries. |
| 8. Skills & Learning Loop | Propose a skill, rule or lesson, run a controlled experiment and compare with the baseline. Retain or discard it based on observed behavior. |
| 9. Delegation Loop | Give each delegate a bounded task, relevant context and an acceptance check. Verify returned evidence before integrating the work. |
| 10. Conversation Audit Loop | Inspect recent real sessions, trace behavior to execution records, reproduce the defect, fix its cause and replay the relevant case. |
| 11. Knowledge Preservation Loop | Record decisions, checks and limitations in the relevant project document and Obsidian note. Link evaluation results from the existing vault index so later work can reuse them. |
| 12. Release & Acceptance Loop | Review the product version for every substantial campaign. Record the milestone decision, verify and preserve the change, integrate when authorized, then build, install and record owner acceptance when it occurs. |
| 13. Autonomous Engineering Loop | Orchestrate bounded, repeated improvement cycles. An engineering agent (Claude Code, Codex, later EchoSpeak) fixes what independent evaluation measured; only evidence keeps a change. Use `apps/backend/scripts/auto_test_fix.py` and the [auto-test-fix skill](../.agents/skills/auto-test-fix/SKILL.md). The evaluation layers are in [agentic evaluation](research/agentic-evaluation.md). |

### Version review in Loop 12

Record the accepted changes since the previous product milestone and choose a patch for fixes and minor corrections, a minor version for significant features or architectural improvements, or a major version for breaking changes or a major product transition. An individual PR or website-only campaign can retain the current version. Record the reason once for the campaign.

Use `apps/desktop/src-tauri/tauri.conf.json` as the canonical product version. Align the runtime constants, package manifests and their lockfiles, add a dated milestone note under `docs/releases/`, and run `python3 scripts/check-version.py` from the repository root. Preserve historical versions in their original release notes. Record the source revision and version, the versions observed in the installed desktop, terminal and running backend, and the latest published GitHub release separately. Packaging, local installation, owner acceptance and publication each require their own evidence.

### Repository maintenance in Loop 12

After a substantial campaign, fetch main and run `python3 scripts/repository-maintenance.py --report /path/to/private-audit.json`. Review live remote refs and open PRs alongside local worktrees, tags, releases, workflow definitions, deployment history and the version check. Treat each proposed branch as a candidate. Check unique commits, stashes, ignored evidence, dependencies and active sessions before authorizing retirement. Review each release asset, updater reference and documentation link before retiring a tag or release.

To apply an approved local branch retirement, add `--execute --retire-local BRANCH` for each selected merged branch and use a new report path. The utility records exact refs and creates and verifies a bundle before using normal Git branch deletion. Remote deletions, release asset archival and deployment retirement require their own approval, archives and recorded evidence. Keep audit files outside the repository.

## From finding to accepted change

1. **Discover and record.** Inspect the current revision, relevant session evidence, existing issues (open and closed), PRs and the [20-system harness review](research/harness-architecture-2026-11.md). Name the affected systems and their callers. Reproduce the symptom against the baseline. Update the existing issue or open one confirmed, actionable issue with the environment, safe reproduction, expected/observed behavior, affected components, known cause or hypothesis, and measurable acceptance criteria. Keep private prompts, credentials, user data and raw session logs local.
2. **Work on one effort.** Fetch main and record its SHA. Use one scoped branch and temporary worktree for the issue. Prefer `~/Work/echospeak-worktrees/<issue>-<topic>` for new manual efforts. The controller's own `auto/<session>` tree serves this role during an evaluation; pass `--issue NUMBER` on a new run. Preserve existing work when resuming. Check open work before starting a duplicate. Record the issue, owner, branch, tree and base in the issue or campaign record.
3. **Fix and compare.** Exercise the failure first, change its cause, repeat the check, then exercise adjacent behaviors and at least one independent criterion. Record the tested SHA and before/after results, including losses. Use the native evidence ladder: V0 claimed, V1 observed tool success, V2 checked after the final change, V3 corroborated by two kinds of checks or independent sources, V4 confirmed by the owner. Record actual owner acceptance separately. Use only verified subscription-backed engineering clients or local models. Stop on exhaustion or uncertain billing. Preserve the sandbox, permissions and held-out evaluation boundaries.
4. **Propose.** The outer engineering session handles GitHub for the campaign. The bounded driver keeps its existing scoped tools. Use `review --session <dir> --github` for a local Markdown draft of the issue reference, decisions and before/after scores. Inspect full local evidence with ordinary `review`. Review the diff for private content and link redacted findings to the issue. Push the scoped branch normally and open one PR to main with `Closes #N`, reproduction, cause, before/after measurements, independent checks, compatibility, limits, and release/install impact. Use `Refs #N` for partial fixes. A rejected arm belongs in the issue history with its result and the evidence needed to reproduce it.
5. **Accept.** Integrate through a PR when authorized to merge, the diff is in scope, required checks pass on the reviewed head, the independent evidence meets the issue criteria, and required reviewers have approved. Inspect conflicts and rerun affected checks if either base or head moves. Pin the merge to the reviewed head (for example `gh pr merge N --merge --match-head-commit SHA`). A security-boundary change, disputed measurement or owner-only acceptance criterion needs owner review. Verify the remote merge SHA, check issue closure and track residual defects separately.
6. **Close out.** Record evidence in the issue, PR, relevant research note and vault index. Confirm whether release and installation are required and separately authorized. Use `auto_test_fix.py reconcile --session PATH --pr NUMBER --reviewed-head SHA` to read and bind the GitHub checkpoints to the session. After integration, provide an owner-attested `--evidence FILE` JSON record with `issue`, `pr`, `head`, `merge_commit`, `issue_update`, `technical_record`, `obsidian_record`, and `release_status` (`installed_verified` or `not_required`). Preserve rejected and blocked results alongside their evidence. Distinguish source-only work, packaged checks, deployment and personal acceptance.
7. **Sweep, then continue.** Run the [issue sweep](#every-session-ends-with-an-issue-sweep) before the session's final report. Reconcile existing work before duplicating it. If one task waits for approval, choose independent authorized work from the bounded issue queue. Use `auto_test_fix.py continue --issues N M` to select an open issue. Add `--start` to begin one cycle with the existing driver under its budget and billing checks. Keep the legacy cleanup proposal in issue #120 outside routine engineering queues.

## Issue and branch discipline

These rules keep the issue list and the branch list true. They apply to every session, by Claude Code and Codex alike.

### Every issue carries exactly one status

Each open issue has one of these five labels, and only one. An issue with no status label, or with two, is a defect in the list and is fixed in the next sweep.

| Label | Meaning | What the issue must say |
|---|---|---|
| `fixing-now` | Someone is working on it in the current session or campaign. | The branch or worktree. |
| `waiting-for-merge` | The fix exists in an open PR and waits for the owner. | The PR number. |
| `needs-owner-decision` | The next step is a choice only the owner can make. | The question, and a recommendation. |
| `parked` | Deliberately set aside. | **The reason, and the condition that would un-park it.** A parked issue without both is `unplanned`. |
| `unplanned` | Real, but nobody has a plan for it yet. | Nothing more. |

### Every session ends with an issue sweep

Before the final report, check each open issue against current `main`:

1. Reproduce it where that is cheap and needs no new model runs. Reuse saved runs and replays first.
2. Update its status label and the note the label requires.
3. Where an issue looks fixed or stale, write the evidence in a comment and **propose** closure. The owner closes issues; an engineering agent never closes one unasked.
4. List the proposed closures and every status change in the session's final report.
5. Check the evidence: for every number the session reported, both copies of its raw evidence exist and match ([Raw evidence is kept in two places](#raw-evidence-is-kept-in-two-places)). List anything with one copy, or none, in the final report.

### Every session pays down debt

Alongside its main goal, a session fixes one or two existing issues. Trust and safety bugs come first: anything where Echo says something it can't back, acts without the approval it needs, or can damage the user's files or data.

If more than 10 issues are `unplanned`, the next session is a fix session: it has no new main goal until the count is back to 10 or fewer.

### New issues need a plan

Open an issue only when there is a plan to work it: who, roughly when, and what would count as done. Everything else stays in the backlog file (Echo Labs `backlog/backlog.json`) until it has one. A confirmed, reproducible defect found during a session still gets an issue, with a status label from the start.

### Branches end with their PR

- A branch is deleted when its PR merges or closes. Both repositories delete head branches automatically on merge; a closed, unmerged PR's branch is deleted in the same session unless a written reason to keep it is on the PR.
- A branch without a PR lives at most 14 days. After that it needs a written reason (in an issue, or in the session report), a PR, or deletion with the owner's approval.
- Deleting a branch that holds unmerged work still needs the owner's approval naming the scope, as [Preservation and retirement](#preservation-and-retirement) requires. Record the full branch name and tip SHA before any deletion so it can be restored.
- Remove the local worktree with its branch.

## Publishing

These rules decide what goes on the website. The full text, with the checklist to fill in before proposing a post,
is in [publishing.md](publishing.md). Publishing anything needs the owner's approval; an engineering agent proposes
it in a PR.

### The Echo Research bar

A finding is published in Echo Research (the research section of the website) only if it passes all four:

| Test | It passes when |
|---|---|
| **New** | It isn't already well known. |
| **Useful** | Someone building or running local models could act on it. |
| **Measured** | It has numbers, a method, and enough runs for the claim it makes. |
| **Honest** | It states what was not tested. |

A negative result qualifies when it changes what people should do. Discovering something is not by itself a reason
to publish it.

### Four kinds of content, kept separate

| Kind | Where it goes |
|---|---|
| A small update | A few lines in the changelog (`CHANGES.md`) and its release note. |
| A major release, such as 12.0.0 | Its own visual launch page, with the download at the bottom. |
| A model release | Its own page. Never merged with a harness release. |
| Research | Echo Research, only when it passes the bar. |

A release is not automatically research.

### One rule across all four

Every number on any page links to its evidence: a committed report, or a file in it, that contains that number.

## Preservation and retirement

### Raw evidence is kept in two places

Raw evidence is what a reported number was counted from: run records, transcripts, traces, server logs, judge outputs. The only copy of the November 2026 raw runs was lost, most likely in a disk clean-up, and the research posts built on them could no longer be re-scored ([research audit](research/research-audit-2026-12.md)).

- **Two copies.** The raw evidence behind any reported number exists in two places before the number is reported: the working copy under the evidence folder, and a second copy on a different disk. A number whose evidence has one copy is reported as "single copy" until the second exists.
- **No deletion without a receipt.** Nothing under an evidence folder is deleted, moved or overwritten without a receipt written first: what is being removed, why, who approved it, and where its other copy is. The receipt stays in the evidence folder's `DELETIONS.md`. This applies to the owner's clean-ups as well as to an agent's; an agent asks before deleting anything there.
- **The sweep checks both.** The session-end sweep compares the two copies (file list and checksums) for the session's own evidence and records the result. A missing or different copy is reported, not repaired silently.

Raw evidence stays local and private; the second copy is on the owner's machine, not in a repository or a cloud service.

- Routine retirement applies only to the named effort's temporary resources. Check the exact branch SHA against remote main (or prove patch equivalence for a squash/cherry-pick), clean index and working tree, untracked **and ignored** files, outstanding stashes, linked sessions and runtime/build dependencies. Preserve unique changes, test outputs and recovery information first. Record the checks and scope in the PR. A clean porcelain status alone misses ignored data.
- For `installed_verified` in a closeout receipt, include `installed_revision` and `release_record`. The controller checks that the installed revision includes the accepted merge and is reachable from main.
- The controller accepts `--retire` only for its own recorded, clean, merged local worktree and branch after accepted evidence is preserved. It checks reachability against current remote and local main, the exact PR head, worktree identity and running process directories. Only its exact dependency symlinks can be removed before ordinary Git worktree retirement. Review ignored evidence, linked sessions and runtime dependencies before invoking it. GitHub publication, merge, install and legacy cleanup remain outer-session decisions under the existing approval policy.
- **Explicit owner approval naming the scope is required for bulk branch deletion, force pushes, destructive resets, or removing unique work.** A cleanup plan, archive, tool permission or request for organization does not authorize those actions. Leave existing worktrees awaiting owner cleanup approval. An unsuccessful cycle with edits stops for review. Inspect partial changes before starting follow-up.
- **Git history.** Use main and its normal remote as the working baseline. Before an exceptional retirement, inventory full ref names and OIDs and relevant stashes, save a verified bundle only where existing copies do not cover unique history, and test recovery in an empty repository. Verify the manifest and reachability of each ref. Preserve any uncommitted files and ignored evidence separately. The existing 11.15 archive and restore procedure are in the [workspace audit](research/workspace-governance.md).
- **User data.** Keep private backups outside Git with owner-only access. Before a migration or release, identify the actual data directory and check active work. Use a quiescent snapshot or SQLite's online backup for live databases and coordinate the remaining files at the same boundary. Include chats, project metadata, memory, settings and agents, and account for credentials separately. Verify a private isolated restore with SQLite integrity checks and representative record/file comparisons. Store an encrypted recovery copy on owner-controlled independent storage when available. Reuse a current verified backup; rotate only after its successor passes a restore check.

## Model evaluations and handoff

### Formal proof obligations

Architecture and security review choose a concrete invariant, its production boundary, and which state transitions it covers. For changes to canonical memory visibility, run the normal Python regressions and `tools/formal/check.py` using the pinned local Lean 4 toolchain. The controller runs this additional gate after the Python checks for changes to `agent/memory.py`. Missing tooling or an incomplete proof blocks that obligation.

The gate checks the named statements, audits allowed axioms, replays the compiled proof through the kernel, and compares the production predicate with Lean-generated decisions. Record the theorem, assumptions, a negative control, and the separate runtime results. Use the existing V0–V4 ladder for the complete application claim. [Formal verification and the optional proof tool](research/formal-verification.md)

Reuse the native harness, execution loop, permissions, sandbox, delegation, skills, memory and provider integrations. Start with existing regression tests, conversation evidence and architecture reviews. A change to the architecture or prompt needs a demonstrated cause and a measurable improvement.

For a model evaluation, use Qwen4-35B-A3B as the reference unless the owner specifies otherwise. Use the existing campaign runner, model recorder and independent judge. Weight completion **30%**, tool execution **25%**, efficiency **20%**, recovery **15%** and security **10%**. Report failures, security findings and regressions alongside the score. Choose cases that exercise the behavior being changed. See the [model-harness-testing skill](../.agents/skills/model-harness-testing/SKILL.md).

At handoff, name the change and its cause, record the baseline and final checks with their outcomes, and identify remaining limitations and the steps ready for owner testing. Preserve user data, conversations, credentials and existing work. Pushing, merging, publishing and destructive operations require authorization.

Record the release and installation state separately. A passing baseline starts an investigation; a reproducible defect calls for a justified fix and a post-change check.

**Hill climbing, in one line:** define the target, measure a baseline, try an improvement, verify it, keep the best result, and stop when the target is met or progress stops. It is a disciplined way to measure progress and know when to stop or ask. It doesn't promise the optimum, and it isn't "repeat until it works".

### One heavy job at a time

The workstation has 16 GB of memory. On 13 December 2026 a local model run, a full backend test suite and two reviewer agents ran side by side. With memory at 95% and swap at 90% (22.5 of 24.9 GB), systemd-oomd killed the session's own terminal scope: 464 processes, holding 10.8 GiB of swap. The lab model server that used the most memory ran as its own systemd unit, outside that scope, and survived. Overcommitting can kill your session and all its background work rather than the server that used the memory.

- **Heavy jobs:**
  - a local model run (a lab model server and the evaluation driving it);
  - a full test suite;
  - a browser lab.

  A queue of model runs counts as one heavy job from its first run to its last, so no suite runs in the gaps between runs. A subagent counts as the heaviest job it may run. A reviewer told to only read is light. One that may run a suite or a browser lab is heavy and waits its turn. Write "reading only" in its brief when you mean it.
- **Never two at once.** Before starting one, confirm that no other heavy job is running on the machine: yours, another agent's or the owner's. Check the lab servers by however they were started (this session's scripts name their units `echolab-*`, so `systemctl --user list-units 'echolab-*'`), and test runs with `pgrep -af pytest`.
- **Check memory before each one starts.** Run `free -m` and record its output in the job's log. Start only if `available` is at least 6,000 MiB and swap `used` is under 12,000 MiB. Otherwise, stop your own idle jobs and lab servers and check again. If memory is still short, wait for your running job to end or tell the owner. Stop only your own processes, never another agent's or the owner's. During a run, the [model-harness-testing skill](../.agents/skills/model-harness-testing/SKILL.md#memory-on-a-16-gb-machine) keeps its own memory watchdog.
- **Light work can go alongside:** reading, editing, targeted tests, Git and GitHub.
- **Stop your own lab servers when their run ends.** An idle server still holds memory.
- **Never sit idle on a heavy job.** Start it in the background (its own unit, through the lock) and do light work while it runs: reviews, records, small edits, research, the next card. Wait with nothing else to do only when nothing else is left. (Owner, 15 December 2026.)
- **Keep tests short, overnight too.** Size every measurement as runs × minutes before it starts and pick the smallest set that decides the question; a long, repeated run needs a decision that depends on it.
- **Affected tests while working.** Mid-change runs may use `tools/testsel/affected.py BASE..HEAD`, which prints the test files to run with a reason each, from a map that `tools/testsel/trace_plugin.py` (`pytest -p trace_plugin`) writes to `.test-state/testmap/`. Unknown means everything: no map, a stale map (over 50 commits), a different venv, a changed `conftest.py` or test helper, or a changed file no test touched all select every test file. It never replaces the pre-merge sealed full suite (backend and terminal), the safety and attack checks, or the release gates, and it is not the auto loop's full-suite gate. `run-sealed-suite.sh` now also writes `backend-junit.xml` and `terminal-junit.xml` (a report only).

## Session rules

Adopted 14 December 2026 (session s13). Several are adapted from the Gauntlet Loop (Matt Shumer) and pstack (Cursor, MIT); nothing from either is installed.

**Budget and bar**

1. **Budget.** A session states its time box and GPU budget at the top. A measurement states runs × minutes before it starts. No single measurement goes over 60 GPU-minutes unless the session prompt names it. A memory wait over 10 minutes is a skip, recorded.
2. **A bar before work starts.** Write the pass rule first. Visual work names a real product to match. Work with no bar does not start: ask.
3. **[Feature register](feature-register.md).** Every feature is On, Shelf or Dropped. A shelf item gets no GPU time until its promotion test is written there and the owner picks it.

**Numbers**

4. **Pulse and proof.** A pulse is one run of a fixed small set every session: the seven held-out tasks (H1–H7) and the two long tasks of the harness evaluation, on the local main model (today Qwen4-35B-A3B; another model only when the owner names it), plus one sleep-and-restore timing, on lab servers only. A proof is five runs or more per side, alternating, with a control, run only when a decision depends on it. A one-run number is always labelled as one run.
5. **Three numbers lead every report:** finished on their own (no step-limit stop, no "continue"), time to first reply (after sleep, and the median awake), and pass rate.
6. **Before trusting a number, answer:**
   - What limits it?
   - Was each side set up the same?
   - Does it break a known limit?
   - Did anything error?
   - Does it reproduce?
   - Does it matter end to end?
   - Did the work really happen?

   Report the middle value and the range.
7. **Blind tests.** Use an unchanged control and at least two trials. Write the pass mark before the run. The tested model never sees the words test, eval or benchmark.
8. **Proofs.** Every proof is shown failing on a deliberately broken version. It records the files it covers and the commit it was last checked against, and it states its scope and assumptions.

**Working**

9. **Decision log from the first minute.** Keep one row per decision: time, phase, decision, why, a pointer to the evidence, and the result. Never edit a row. A new row supersedes a wrong one. At the end, check the log against what happened.
10. **Reviews.** Use a fresh reviewer every round, never one who saw the last draft. A finding counts only with a command and its output. After five rounds the change goes to the owner. Compare visual work blind, side by side, with its named reference.
11. **After two failed fixes that share an assumption,** write the assumption down and test it before trying a third.
12. **On a pause or a crash,** commit the work in progress and write a resume note.
13. **Before any install,** the full backend and terminal suites run on the merged result, sealed as for every full suite, not only on each change alone.
14. **Lab isolation is a hard gate.** A lab refuses to start if it can open the owner's data folder or reach his model servers (127.0.0.1 ports 8080, 8081 and 11434); run it in a network namespace (`unshare -r -n`) with its own data folder.

**Reporting**

15. **Reports.** The body is at most 150 lines, in this order:
    - the three numbers;
    - what changed for the owner;
    - what is installed;
    - what waits for him;
    - the attention list.

    A reviewer on a different model from the builder's reads the decision log and the report and writes the attention list. Details stay in files. A `CLAUDE-PACK.md` goes with the report: plain text the owner can paste to Claude in one go.
16. **Research.** A session publishes at most one write-up, and only if it passes [the Echo Research bar](#the-echo-research-bar). Otherwise it publishes none.

## What goes where

| Layer | Put here | Don't put here | In this repo |
|---|---|---|---|
| **Repository instructions**: loaded every session, always true | Build and test commands, conventions, boundaries ("never merge or publish"), test policy ("targeted tests only"), environment facts | Task goals, one-off decisions, long procedures | `CLAUDE.md` (Claude Code), `AGENTS.md` (Codex), project instructions (Echo, via `home.instructions_section`) |
| **Skills**: loaded when a class of task needs them | Reusable procedures with their own checks: documentation, releases, reviews, a deploy | Facts every task needs (those belong in the repository instructions); this task's goal | `.agents/skills/*`, Claude Code skills, Echo's approved agent skills |
| **Task prompt**: this one task | The objective, acceptance criteria, the check, constraints, stop conditions | Repeating repository instructions; step-by-step implementation | The template below |

Keep repository instructions short: every line is paid for on every request, and a long file buries the rules that matter. If a rule only applies to one kind of task, it belongs in a skill.

## The template

Copy it, delete the sections that don't apply, and keep each section to a few lines.

```text
OBJECTIVE
What should be true when this is done, in user terms: <outcome>.
Acceptance criteria (verifiable):
- <criterion 1>
- <criterion 2>
Needs human judgment (not checkable by a command): <e.g. visual polish, wording> - or "none".

RESEARCH
Read first: <files, docs, PRs, prior reports>. Prefer primary sources and the actual code over assumptions.
Depth: <light | substantial>, in proportion to the task.

ENVIRONMENT
Available: <runtimes, test tools, services, credentials that already exist>.
Not available / not allowed: <paid services, new permissions, network, merging, publishing>.
If something essential is missing, say exactly what and stop. Don't work around a permission.

VERIFICATION
Check: <the command(s) that decide success, e.g. `pytest -q tests/test_parser.py`>.
Baseline first: run the check before changing anything and record the result.
Metric (optional, for improvement work): <name> <lower|higher> is better, target <value>.
Correctness guard: <the tests that must keep passing while the metric improves>.
Never weaken a check, edit tests to pass, or redefine the objective to fit a result,
unless the task is to change the tests.

ADAPTATION
After each attempt, compare against the best result so far. Use the evidence (expected vs actual,
failing tests, errors), not a guess. If it got worse, return to the best state. If several attempts
haven't improved, change hypothesis or report the blocker. Don't retry variations of the same fix.

COMPLETION
Stop when the check passes (and the target is met), when the owner approves a judgment call,
or when a blocker needs the owner. Report:
- what changed, and where
- verification evidence (commands and their results)
- what isn't verified, and remaining uncertainty
- blockers, and what would unblock them
Partial completion is reported as partial.
```

### Small tasks: three lines

> Fix the off-by-one in `paginate()` (`api/pages.py`). Done when `pytest -q tests/test_pages.py` passes; don't touch other tests. Report the diff and the test result.

If the objective, the check and the stop condition fit in one sentence, the full template is overhead.

## Per harness

The template is the same everywhere. Each harness keeps its own loop, tools, models and approvals.

- **Claude Code.** Repository rules live in `CLAUDE.md`, and procedures in skills. Put the template in the task message. Plan mode suits the Research stage of large work. Claude Code runs the checks with its own tools. Ask for targeted tests by name; the repository instructions already say not to run full suites, except the sealed full suites before an install (session rule 13).
- **Codex.** Repository rules live in `AGENTS.md`. The template goes in the task, and the Environment section should state the sandbox and approval mode the run has. Codex's own runtime executes. EchoSpeak doesn't change it.
- **Echo Native (Agents and Code).** The Objective and Verification sections map onto `set_objective` (objective, criteria, check, metric). EchoSpeak then measures every check. It sends back progress against the baseline and the best result, the failing tests and first error, regressions and stalls, and the bottleneck class, attached to each check's result. Completion is computed from that evidence and shown under the answer: verified, checks pass, partly verified, failing, not verified or blocked. Echo calls `set_objective` itself for substantial work; you can also give the template in the message.

## Example: an optimisation with a correctness guard

```text
OBJECTIVE   Make `parse_log()` faster on large files without changing its output.
            Criteria: mean time on bench/large.log under 100 ms; all parser tests pass.
RESEARCH    Read parser/log.py and its tests; check how the file is read (I/O vs regex).
ENVIRONMENT Python 3.12 venv in .venv; hyperfine installed; no network needed.
VERIFICATION Baseline: `hyperfine "python bench.py"` and `pytest -q tests/test_log.py`.
            Metric: mean, lower is better, target 100 (ms). Guard: tests/test_log.py stays green.
ADAPTATION  Keep the fastest version that passes the tests. If a change breaks the tests, undo it first.
COMPLETION  Report baseline vs final timing, the test result, and what was tried and dropped.
            If 100 ms isn't reachable, report the best verified result and why.
```

## Anti-patterns

- **"Keep going until it works."** There's no measure and no stop. Give a check and a stop condition.
- **Prescribing the implementation.** It closes off better solutions. Say what must be true; leave the how to the agent.
- **Vague success** ("make it better"). Name a check, or say the outcome needs the owner's judgment.
- **Letting the check move.** Changing the tests, the benchmark input or the objective to fit a result is reward hacking.
- **Optimising only against known fixtures.** Include a check the agent didn't write, or an independent one such as real data, a build, or the owner's eyes.
- **Hiding partial work.** "Done" with failing checks is worse than "3 of 4 criteria verified; the fourth is blocked by X".
