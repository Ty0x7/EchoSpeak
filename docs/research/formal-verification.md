# Lean 4 verification and proof checking

EchoSpeak uses a local Lean 4 model for the canonical memory visibility predicate. Lean elaborates the proposition and tactics into a proof term. Its kernel checks the term. Lake builds the dependency-free project and `leanchecker --fresh` replays the compiled module in a separate invocation of the same kernel. The gate also audits each named theorem's transitive axioms. [Proof validation](https://lean-lang.org/doc/reference/latest/ValidatingProofs/) · [Lake](https://lean-lang.org/doc/reference/latest/Build-Tools-and-Distribution/Lake/)

## Reviewed property and scope

The five statements in [MemoryVisibility.lean](../../tools/formal/MemoryVisibility.lean) require an active row and the current owner for a successful read. They exclude a modern project row after switching away from its project ID, even if paths coincide. Legacy project rows need the matching nonempty path. A different session cannot read the session row. Retirement revokes visibility in every context. IDs are normalized and empty means absent. The audited axiom allowlist is `propext`, `Classical.choice`, and `Quot.sound`.

The finite conformance check compares 11,664 Lean-generated decisions with `AgentMemory._record_visible`. Its identifiers represent equal, unequal and absent values. The proof is about this model. Runtime suites separately exercise parsing, storage, permissions, API routes, agent behavior, and scope changes. This obligation does not cover every recall path, concurrent state transitions, string normalization or all of Python.

## Reproduce

Use the official Linux distribution of Lean 4.36.0. The published x86-64 archive SHA-256 is `2b7ab1ed8b92d2e6abfaf41344823b510064dbc9c0260cac73eb496ab2dea6eb`. Verify it before extraction. Set `ECHOSPEAK_LEAN4_ROOT` to the extracted absolute path. From the repository root run the existing backend Python environment.

```sh
apps/backend/.venv/bin/python tools/formal/check.py
cd apps/backend
.venv/bin/python -m pytest tests/test_formal_verification.py tests/test_memory_scope_and_obsidian.py
```

The first command requires the pinned compiler, Lake build, theorem audit, independent replay and Python/Lean parity. It exits nonzero for missing tools, theorem errors, unapproved axioms or a mismatched decision. The second command separately verifies runtime behavior. [Pinned toolchain release](https://github.com/leanprover/lean4/releases/tag/v4.36.0)

## Rule of Two: after outside content, an outward action asks

[RuleOfTwo.lean](../../tools/formal/RuleOfTwo.lean) models `agent/lean/policy.py` `evaluate`. It covers the decision for one tool call, branch by branch in production order. Two theorems hold for every call once the turn has read outside content (`tainted_by` is not empty) and the call is an outward action (`is_external_action`):

- `taintedOutwardNeverAllowed`: the decision is never `allow`.
- `taintedOutwardUnattendedDenied`: when nobody can approve (not interactive), the decision is `deny`.

`brokenFails` is the negative control. It takes one plausible regression, "screen control after reading only the screen needs no ask", and shows that the regression breaks the invariant. The same tactic script fails on that broken rule.

[check_rule_of_two.py](../../tools/formal/check_rule_of_two.py) does the following:

1. Builds the module with the pinned toolchain.
2. Audits the three statements' axioms. Today both theorems use only `propext`, and the control uses none.
3. Replays the module with `leanchecker --fresh`.
4. Compares all 1,344 Lean decisions with production `policy.evaluate`.

The model fixes some helper predicates as booleans, and the checker sets them from each vector: a stored secret in the arguments, a blocked app, a secrets path that is not a plain read, and the terminal's network/host mode. When the production rule was deliberately broken in the same way as the control, the comparison failed on `(screen, screenOnly, not interactive)`: allow instead of deny.

`tests/test_rule_of_two_invariant.py` checks the invariant directly on production, without Lean. It covers every listed outward tool, every screen-control tool, an MCP action and a networked command, under three kinds of taint. It also fails on the broken rule.

The test also covers a `connection` action, `where=host` commands, and host terminal mode. In a review, each of those paths was mutated away in turn, and each mutation fails the test.

**Scope.** This is the decision for one call. It does not cover:

- "For this chat" grants;
- the owner's approval mode `never`;
- what the owner answers when asked.

The invariant is only as strong as two lists: the sources that set taint, and the outward tools.

- **Taint.** It comes from `_note_source` and `policy.holds_outside_text`. A failed result counts too, unless it is
  known to be in EchoSpeak's own words (#357). So does `curl` or `wget` of a web address with no network flag, on this
  PC or in a sandbox whose internet is always on. So does a file in the
  Downloads folder, read with `file_read`, `file_search` or a terminal command (`agent/lean/downloads.py`; owner
  decision, December 2026). Project files and files elsewhere on disk set none, by the same decision; a project
  attached from inside Downloads counts as a project. These outside texts still set no taint:
  - a Downloads file copied into a project first, or opened by a script whose command doesn't name it;
  - on this PC, other programs that go online without the call saying so (`gh`, `git`, package managers, scripts).
- **Outward tools.** `tests/test_external_actions_match_registry.py` checks `EXTERNAL_ACTIONS` against the registered
  tools. `web_search` is not on the list (PR #466 is open for it).

Those gaps are tracked in #357. The proof says nothing about them.

Run it with `apps/backend/.venv/bin/python tools/formal/check_rule_of_two.py`, after setting `ECHOSPEAK_LEAN4_ROOT` as above.

## Optional MCP capability

Use the existing MCP settings and approval flow. Configure a new server named `lean_proof` with the absolute backend Python path, the argument `/absolute/path/to/tools/formal/lean_mcp.py`, and an environment entry `ECHOSPEAK_LEAN4_ROOT` pointing to the verified distribution. Set `allow_global: false` and list the authorized `project_ids`. Add `session_ids` to narrow that access further. Leave `accept_server_read_only_hints` disabled. Review and approve the configured server. In the authorized project, use an agent with the connector in its toolsets and approve each call under the existing MCP action policy. The bundled `lean-proof-check` Agent Skill is available for separate import and approval.

The adapter checks a single proposition and proof term. It accepts `∀ n : Nat, n = n` with `by intro n; rfl` and returns `verified: true`, Lean 4.36.0 and an empty axiom list. An invalid term returns Lean's diagnostics, including unresolved goals where available. The submitted strings are parsed as complete terms and inserted into a single generated theorem. Imports, paths and commands are outside the request schema.

The compiler runs with empty inherited environment, a new network and PID namespace, disabled nested user namespaces, read-only toolchain and system libraries, a bounded temporary directory, and no home or workspace mounts. The adapter limits input and diagnostics, runs one check at a time, uses a 9-second wall deadline and a 5-second CPU limit, and terminates the worker on cancellation. It logs proof digest, status and timing. The ordinary EchoSpeak runtime does not install or ship the Lean distribution.

## Alternatives reviewed

Mathlib provides a large library that is useful for deeper mathematical workloads. This invariant fits Lean's core, leaving no third-party Lake dependencies. The Lean LSP MCP project offers builds, source-file retrieval, imports, remote premise search and an interactive REPL. Those are useful in a designated Lean workspace and exceed the access needed for this connector. TLC can model-check finite state machines with richer interleavings. The initial obligation uses theorem checking for equality and ownership on arbitrary identifiers and uses finite vectors only for production conformance. [Mathlib](https://github.com/leanprover-community/Mathlib4) · [Lean LSP MCP tools](https://github.com/oOo0oOo/lean-lsp-mcp/blob/main/docs/tools.md) · [TLC](https://lamport.azurewebsites.net/tla/book-01-08-21.pdf)
