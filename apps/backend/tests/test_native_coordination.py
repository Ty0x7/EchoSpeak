from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import threading
import time

import pytest

from agent.state import StateStore
from agent.coordination import Coordinator, WorkBudgetExhausted, operation_snapshot
from agent.admission import Admission


def setup_work(tmp_path, **kwargs):
    store = StateStore(tmp_path)
    ledger = store.coordination
    row = ledger.create(objective="Read the project release", agent_id="echo", tools=["file_read", "file_write"], **kwargs)
    return ledger, row


def test_claim_and_occurrence_are_atomic_and_idempotent(tmp_path):
    ledger, row = setup_work(tmp_path, key="daily:2026-10-26T08:00Z")
    again = ledger.create(objective="other", agent_id="echo", key="daily:2026-10-26T08:00Z")
    assert again["id"] == row["id"]
    def claim():
        try:
            return ledger.claim(row["id"])
        except PermissionError:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        claims = list(pool.map(lambda _: claim(), range(6)))
    assert len([claim for claim in claims if claim]) == 1


def test_dependency_principal_transfer_and_revision_boundaries(tmp_path, monkeypatch):
    ledger, row = setup_work(tmp_path)
    dep = ledger.create(objective="Review", agent_id="scout", dependencies=[row["id"]])
    with pytest.raises(PermissionError):
        ledger.claim(dep["id"])
    with pytest.raises(KeyError):
        ledger.get(row["id"], principal="discord:attacker")
    ctx = ledger.claim(row["id"])
    ledger.finish(ctx, status="completed", evidence=["source:release"], verification="observed")
    ledger.claim(dep["id"])
    with pytest.raises(PermissionError):
        ledger.transfer(dep["id"], "echo", revision=1)


def test_children_cannot_expand_tools_or_survive_parent_cancel(tmp_path):
    ledger, row = setup_work(tmp_path, budget={"children": 1})
    ctx = ledger.claim(row["id"])
    child = ledger.create(objective="Help", agent_id="forge", parent_id=row["id"], tools=["file_read", "terminal"])
    assert child["tools"] == ["file_read"]
    child_ctx = ledger.claim(child["id"])
    with pytest.raises(PermissionError):
        ledger.check(child_ctx, "terminal")
    with pytest.raises(PermissionError):
        ledger.create(objective="Too many", agent_id="forge", parent_id=row["id"])
    parent = ledger.get(row["id"])
    ledger.transition(row["id"], "cancelled", revision=parent["revision"])
    with pytest.raises(PermissionError):
        ledger.check(child_ctx, "file_read")
    assert ledger.finish(ctx, status="completed")["status"] == "cancelled"


def test_crash_after_write_intent_is_unknown_and_never_blindly_retried(tmp_path):
    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    ledger.action_intent(ctx, "call", "file_write", {"path": str(tmp_path / "result")}, read_only=False)
    restarted = StateStore(tmp_path).coordination
    recovered = restarted.get(row["id"])
    assert recovered["status"] == "unknown"
    with pytest.raises(PermissionError):
        restarted.transition(row["id"], "ready", revision=recovered["revision"])
    restarted.transition(row["id"], "ready", revision=recovered["revision"], reconciliation="Inspected disk: write did not happen")
    assert restarted.claim(row["id"])


def test_read_interruption_and_budget_revocation(tmp_path):
    ledger, row = setup_work(tmp_path, budget={"tokens": 4})
    ctx = ledger.claim(row["id"])
    ledger.action_intent(ctx, "read", "file_read", {}, read_only=True)
    restarted = StateStore(tmp_path).coordination
    recovered = restarted.get(row["id"])
    assert recovered["status"] == "interrupted"
    restarted.transition(row["id"], "ready", revision=recovered["revision"])
    ctx = restarted.claim(row["id"])
    restarted.account(ctx, 4)
    with pytest.raises(PermissionError, match="budget"):
        restarted.check(ctx)


def test_default_budget_is_renewed_only_at_the_boundary_up_to_the_cap(tmp_path):
    ledger, row = setup_work(tmp_path, renewable_budget=True)
    ctx = ledger.claim(row["id"])
    assert ledger.extend_budget(ctx, WorkBudgetExhausted("tokens", 64000)) is None
    for limit in (64000, 128000, 192000, 256000):
        ledger.account(ctx, 64000)
        with pytest.raises(WorkBudgetExhausted, match="tokens") as caught:
            ledger.check(ctx)
        assert ledger.extend_budget(ctx, caught.value) == (limit + 64000 if limit < 256000 else None)
        assert ledger.extend_budget(ctx, caught.value) is None
        assert ledger.get(row["id"])["budget"]["seconds"] == 900


@pytest.mark.parametrize("opts", [{"budget": {"tokens": 64000}, "renewable_budget": True}, {}])
def test_explicit_or_unattended_budget_is_hard(tmp_path, opts):
    ledger, row = setup_work(tmp_path, **opts)
    ctx = ledger.claim(row["id"])
    ledger.account(ctx, 64000)
    with pytest.raises(WorkBudgetExhausted) as caught:
        ledger.check(ctx)
    assert ledger.extend_budget(ctx, caught.value) is None


def test_exact_approval_revalidates_files_policy_and_consumes_once(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    target = tmp_path / "file.txt"
    target.write_text("before")
    args = {"path": str(target), "content": "after"}
    ledger.approval(ctx, approval_id="one", tool="file_write", args=args, summary="Write", reason="mutation")
    StateStore(tmp_path)  # interrupted approval remains pending
    ledger.decide("one", "allow")
    assert ledger.consume_approval(ctx, "file_write", args)
    assert not ledger.consume_approval(ctx, "file_write", args)
    ledger.approval(ctx, approval_id="two", tool="file_write", args=args, summary="Write", reason="mutation")
    target.write_text("changed while waiting")
    with pytest.raises(PermissionError, match="stale"):
        ledger.decide("two", "allow")


def test_delivery_unknown_is_not_requeued_and_proposals_are_inactive(tmp_path):
    ledger, row = setup_work(tmp_path)
    proposal = ledger.proposal("specialist", {"name": "Research"})
    assert proposal["status"] == "pending"
    delivery = ledger.enqueue(key="result", channel="discord", destination="owner-id", text="result", work_id=row["id"])
    assert ledger.enqueue(key="result", channel="discord", destination="owner-id", text="retry")["id"] == delivery["id"]
    ledger.delivery_state(delivery["id"], "sending")
    restarted = StateStore(tmp_path).coordination
    assert restarted.view("deliveries")[0]["status"] == "unknown"
    with pytest.raises(PermissionError):
        restarted.delivery_state(delivery["id"], "sending")


def test_corrupt_and_future_schema_preserved(tmp_path):
    path = tmp_path / "coordination.json"
    path.write_text('{"version":99}')
    with pytest.raises(RuntimeError, match="unreadable"):
        StateStore(tmp_path)
    assert json.loads(path.read_text())["version"] == 99


def test_additive_legacy_migration_preserves_backup(tmp_path):
    path = tmp_path / "coordination.json"
    path.write_text(json.dumps({"works": {"old": {"id": "old", "owner": "echo", "principal": "owner", "status": "canceled"}}}))
    ledger = StateStore(tmp_path).coordination
    assert ledger.get("old")["agent_id"] == "echo"
    assert ledger.get("old")["status"] == "cancelled"
    assert path.with_suffix(".v0.backup.json").exists()


def test_admission_bounds_concurrency_and_cancel(tmp_path):
    gate = Admission(slots=1, aging_seconds=.01)
    started = threading.Event()
    cancel = threading.Event()
    def worker():
        with gate.enter(cancel=cancel):
            started.set()
    with gate.enter():
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(worker)
            time.sleep(.03)
            assert not started.is_set()
            cancel.set()
            with pytest.raises(InterruptedError):
                future.result(timeout=1)
    assert gate.active == 0 and not gate.waiters


def test_state_store_initialization_cannot_overwrite_a_replaced_authority(monkeypatch):
    from agent import state
    replacement = object()
    def initialize():
        state._state_store = replacement
        return object()
    monkeypatch.setattr(state, "_state_store", None)
    monkeypatch.setattr(state, "StateStore", initialize)
    assert state.get_state_store() is replacement


def test_retention_drops_old_finished_history_but_keeps_anything_unresolved(tmp_path):
    """Review R10: the ledger is rewritten whole on every change, so finished history must age out."""
    coord = StateStore(tmp_path).coordination

    def finished(name, *, uncertain=False, delivery=None):
        ctx = coord.claim(coord.create(objective=name, agent_id="echo", project_id=name, tools=["file_write"])["id"])
        action = coord.action_intent(ctx, name, "file_write", {"path": name}, read_only=False)
        coord.action_result(action, ok=not uncertain, outcome="ok" if not uncertain else "lost receipt", uncertain=uncertain)
        if delivery:
            row = coord.enqueue(key=name, channel="chat", destination="s", text=name, work_id=ctx.work_id)
            coord.delivery_state(row["id"], delivery)
        coord.finish(ctx, status="completed")
        return ctx.work_id

    old = finished("old", delivery="accepted")
    unknown = finished("unknown-write", uncertain=True)
    unsettled = finished("unsettled", delivery="unknown")
    notice = coord.enqueue(key="notice", channel="desktop", destination="s", text="reminder")
    coord.delivery_state(notice["id"], "accepted")
    later = time.time() + 31 * 86400
    assert coord.prune(now=time.time()) == 0  # nothing is old yet
    assert coord.prune(now=later) == 1
    works = {w["id"] for w in coord.view("works")}
    assert old not in works and {unknown, unsettled} <= works
    assert all(a["work_id"] != old for a in coord.view("actions") + coord.view("attempts"))
    assert {d["key"] for d in coord.view("deliveries")} == {"unsettled"}  # settled notice aged out too
    assert coord.prune(now=later) == 0


def test_loop_accounted_calls_are_charged_once_by_the_loop_not_the_admission_wrapper(tmp_path):
    """Live: the admission wrapper charged every agent-loop call its full total (the whole re-sent
    conversation), draining a 64k work budget in ~5 steps. Loop calls are charged by the loop only."""
    from types import SimpleNamespace
    from agent.admission import admitted, loop_accounted
    from agent.coordination import work_scope

    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    call = admitted(lambda *a, **k: SimpleNamespace(usage={"prompt": 12_000, "completion": 200, "total": 12_200}))
    with work_scope(ctx):
        with loop_accounted():
            call(None)
        assert ledger.get(row["id"])["tokens"] == 0          # the loop charges this call itself
        call(None)                                            # e.g. a reviewer or summary call
    assert ledger.get(row["id"])["tokens"] == 12_200


def test_an_owner_cancel_ends_waiting_work_and_its_open_approvals(tmp_path, monkeypatch):
    """#250: the owner stopped a turn while an action waited for approval. The work stayed waiting_approval and
    reminders announced the action on later days."""
    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    ledger.approval(ctx, approval_id="list", tool="file_list", args={"path": str(tmp_path)}, summary="List", reason="read")
    work = ledger.finish(ctx, status="cancelled", result="Stopped.")
    assert work["status"] == "cancelled"
    assert ledger.view("approvals")[0]["status"] == "cancelled"
    with pytest.raises(KeyError, match="unavailable"):  # nobody can approve it afterwards
        ledger.decide("list", "allow")


def test_a_turn_that_ends_normally_still_waits_for_its_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    ledger.approval(ctx, approval_id="w", tool="file_write", args={"path": str(tmp_path / "a"), "content": "x"},
                    summary="Write", reason="mutation")
    assert ledger.finish(ctx, status="completed", result="Waiting for approval.")["status"] == "waiting_approval"
    assert ledger.view("approvals")[0]["status"] == "pending"


def test_an_expired_approval_is_not_announced(tmp_path, monkeypatch):
    from agent import attention

    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    store = StateStore(tmp_path)
    ledger = store.coordination
    row = ledger.create(objective="List the folder", agent_id="echo", tools=["file_list"])
    ctx = ledger.claim(row["id"])
    ledger.approval(ctx, approval_id="old", tool="file_list", args={"path": str(tmp_path)}, summary="List", reason="read")
    monkeypatch.setattr("agent.state.get_state_store", lambda: store)
    monkeypatch.setattr("agent.lean.approvals.get_approval_broker", lambda: type("B", (), {"pending_for": lambda self, s: []})())
    assert [i.key for i in attention._approvals()] == ["approval:old"]
    real = time.time
    monkeypatch.setattr("agent.attention.time.time", lambda: real() + 86401)
    assert attention._approvals() == []


@pytest.mark.parametrize("stop", ["turn", "activity"])
def test_parent_stop_preserves_child_reconciliation(tmp_path, monkeypatch, stop):
    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    ledger, parent = setup_work(tmp_path)
    parent_ctx = ledger.claim(parent["id"])
    child = ledger.create(objective="Inspect", agent_id="forge", parent_id=parent["id"], tools=["file_write"])
    ctx = ledger.claim(child["id"])
    args = {"path": str(tmp_path / "destination")}
    action = ledger.action_intent(ctx, "write", "file_write", args, read_only=False)
    ledger.action_result(action, ok=False, outcome="lost receipt")
    ledger.approval(ctx, approval_id="pending", tool="file_write", args=args, summary="Write", reason="mutation")
    if stop == "turn":
        stopped = ledger.finish(parent_ctx, status="cancelled")
    else:
        stopped = ledger.transition(parent["id"], "cancelled", revision=ledger.get(parent["id"])["revision"])
    assert stopped["status"] == "cancelled"
    ledger = StateStore(tmp_path).coordination
    child = ledger.get(child["id"])
    assert child["status"] == "unknown"
    with pytest.raises(KeyError, match="unavailable"):
        ledger.decide("pending", "allow")
    with pytest.raises(PermissionError, match="explicit reconciliation"):
        ledger.transition(child["id"], "ready", revision=child["revision"])
    ledger.transition(child["id"], "ready", revision=child["revision"], reconciliation="Inspected destination")
    assert ledger.view("actions")[0]["status"] == "reconciled"


def test_late_uncertain_receipt_after_stop_can_be_reconciled(tmp_path):
    ledger, row = setup_work(tmp_path)
    ctx = ledger.claim(row["id"])
    action = ledger.action_intent(ctx, "write", "file_write", {"path": str(tmp_path / "result")}, read_only=False)
    active = ledger.get(row["id"])
    ledger.transition(row["id"], "cancelled", revision=active["revision"])
    ledger.action_result(action, ok=False, outcome="receipt lost during stop", uncertain=True)

    stopped = ledger.get(row["id"])
    assert stopped["status"] == "unknown"
    with pytest.raises(PermissionError, match="explicit reconciliation"):
        ledger.transition(row["id"], "ready", revision=stopped["revision"])
    ledger.transition(row["id"], "ready", revision=stopped["revision"], reconciliation="Inspected the destination")
    assert ledger.view("actions")[0]["status"] == "reconciled"


def test_expired_question_does_not_reappear_as_waiting_work(tmp_path, monkeypatch):
    from agent import attention, state
    from agent.lean.approvals import ApprovalBroker

    broker = ApprovalBroker()
    monkeypatch.setattr("agent.lean.approvals.get_approval_broker", lambda: broker)
    monkeypatch.setattr("agent.coordination.policy_snapshot", lambda: {"privacy": "standard"})
    ledger, row = setup_work(tmp_path)
    monkeypatch.setattr(state, "get_state_store", lambda: ledger.store)
    ctx = ledger.claim(row["id"])
    card = ledger.question(ctx, "q", {"question": "Which approach?", "options": ["a", "b"]})
    ledger.finish(ctx, status="completed")
    assert any(item.key == "approval:q" for item in attention._approvals())
    assert not attention._work()

    monkeypatch.setattr(attention.time, "time", lambda: card["expires_at"] + 1)
    assert not attention._approvals()
    assert not attention._work()
