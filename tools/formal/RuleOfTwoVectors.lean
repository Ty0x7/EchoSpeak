import RuleOfTwo
open EchoSpeak.RuleOfTwo

def actionName : Action → String
  | .allow => "allow" | .ask => "ask" | .deny => "deny"

def main : IO Unit := do
  let bs := [false, true]
  let results := Id.run do
    let mut results : Array String := #[]
    for secret in bs do
      for kind in [Kind.reminderTask, .command, .mediaCloud, .screen, .mcpAction, .external, .internal] do
        for blocked in bs do
          for secretPath in bs do
            for plainRead in bs do
              for network in bs do
                for taint in [Taint.none, .screenOnly, .outside] do
                  for interactive in bs do
                    results := results.push (actionName (evaluate ⟨secret, kind, blocked, secretPath, plainRead,
                      network, taint, interactive⟩))
    return results
  IO.println ("[" ++ ", ".intercalate (results.toList.map (fun s => "\"" ++ s ++ "\"")) ++ "]")
