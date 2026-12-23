from echospeak_cli import control


def test_status_row_uses_the_backend_label():
    assert control.where_commands_run({"label": "Auto → Sandbox (bubblewrap)", "resolved": "bwrap"}) == "Auto → Sandbox (bubblewrap)"


def test_status_row_never_shows_the_raw_word():
    assert control.where_commands_run({"resolved": "bwrap"}) == "Sandbox (bubblewrap)"
    assert control.where_commands_run({"resolved": "host"}) == "This PC"


def test_each_command_line_says_where_it_ran():
    from echospeak_cli.tui.state import Run
    from echospeak_cli.tui.theme import Glyphs

    run = Run("r", 0.0, glyphs=Glyphs())
    run.feed({"type": "agent_start", "message_id": "m1", "agent": {"id": "echo", "name": "Echo"}}, 0)
    run.feed({"type": "tool_start", "message_id": "m1", "id": "c1", "name": "terminal", "label": "Running `ls`"}, 0)
    out = run.feed({"type": "tool_end", "message_id": "m1", "id": "c1", "name": "terminal", "ok": True,
                    "done_label": "Ran `ls`", "summary": "Done", "where": "in sandbox", "output": "[ok · 0.1s · sandbox · /w]\na"}, 1)
    assert [b.summary for b in out] == ["Done · in sandbox"]
    out = run.feed({"type": "tool_end", "message_id": "m1", "id": "c2", "name": "terminal", "ok": True,
                    "done_label": "Ran `ls`", "summary": "", "where": "on this PC", "output": "a"}, 2)
    assert [b.summary for b in out] == ["on this PC"]
