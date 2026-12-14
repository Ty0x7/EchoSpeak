/-!
# Rule of Two: after outside content, an outward action always asks

Model of `agent/lean/policy.py` `evaluate` (checked against commit in `check_rule_of_two.py`'s output), branch by
branch, in production order. Inputs are the features `evaluate` decides on; its helper predicates
(`contains_secret`, `blocked_in_command`, `secret_paths_in_command`, `_plain_read`, `is_external_action`'s
terminal mode) are abstracted as booleans. `check_rule_of_two.py` compares all 1,344 vectors with production.

Scope: the decision of one call. Not covered: whether the loop records taint for every outside source, approval
grants ("For this chat"), the owner's approval mode `never`, and what happens after an ask.
-/
namespace EchoSpeak.RuleOfTwo

inductive Kind where
  | reminderTask | command | mediaCloud | screen | mcpAction | external | internal
  deriving DecidableEq, Repr

inductive Taint where
  | none | screenOnly | outside
  deriving DecidableEq, Repr

inductive Action where
  | allow | ask | deny
  deriving DecidableEq, Repr

structure Call where
  secret : Bool
  kind : Kind
  blocked : Bool
  secretPath : Bool
  plainRead : Bool
  network : Bool
  taint : Taint
  interactive : Bool

/-- `is_external_action`: listed outward tools (screen control is one), MCP/connection actions, and terminal
commands with network or on the host (the terminal mode is folded into `network`). -/
def isExternal (c : Call) : Bool :=
  match c.kind with
  | .external | .mcpAction | .screen => true
  | .command => c.network
  | .reminderTask | .mediaCloud | .internal => false

def askOrDeny (c : Call) : Action := if c.interactive then .ask else .deny

/-- `policy.evaluate`, in production order. -/
def evaluate (c : Call) : Action :=
  if c.secret then .deny
  else if c.kind = .reminderTask && c.taint != .none then askOrDeny c
  else if c.kind = .command && c.blocked then .deny
  else if c.kind = .command && c.secretPath && !c.plainRead then askOrDeny c
  else if c.kind = .mediaCloud then askOrDeny c
  else if c.taint != .none && isExternal c then askOrDeny c
  else .allow

/-- The invariant: once the turn has read outside content, an outward action is never allowed without asking. -/
theorem taintedOutwardNeverAllowed (c : Call) (h : c.taint ≠ .none) (e : isExternal c = true) :
    evaluate c ≠ .allow := by
  unfold evaluate askOrDeny
  have ht : (c.taint != Taint.none) = true := by simp [h]
  repeat' split
  all_goals simp_all

/-- Non-interactive (nobody can approve): it is refused outright. -/
theorem taintedOutwardUnattendedDenied (c : Call) (h : c.taint ≠ .none) (e : isExternal c = true)
    (u : c.interactive = false) : evaluate c = .deny := by
  unfold evaluate askOrDeny
  have ht : (c.taint != Taint.none) = true := by simp [h]
  repeat' split
  all_goals simp_all

/-- Negative control (session rule 8): a plausible regression, "what is on screen is our own, so screen control
after reading only the screen needs no ask", breaks the invariant; the proof above would not go through. -/
def brokenEvaluate (c : Call) : Action :=
  if c.kind = .screen && c.taint = .screenOnly then .allow else evaluate c

theorem brokenFails : ¬ ∀ c : Call, c.taint ≠ .none → isExternal c = true → brokenEvaluate c ≠ .allow := by
  intro h
  exact h ⟨false, .screen, false, false, false, false, .screenOnly, true⟩ (by decide) rfl rfl

end EchoSpeak.RuleOfTwo
