"""A picture made on this PC: the terminal can't show it, so it says where the file is."""
from echospeak_cli.render import Renderer

DONE = {"type": "tool_end", "message_id": "m1", "id": "c1", "name": "create_media", "ok": True,
        "done_label": "Made a picture", "summary": "", "output": "{}", "meta": {"saved_file": "/data/files/fox.png"}}


def test_the_finished_picture_says_where_it_is():
    from echospeak_cli.tui.state import Run
    from echospeak_cli.tui.theme import Glyphs

    run = Run("r", 0.0, glyphs=Glyphs())
    run.feed({"type": "agent_start", "message_id": "m1", "agent": {"id": "echo", "name": "Echo"}}, 0)
    run.feed({"type": "tool_start", "message_id": "m1", "id": "c1", "name": "create_media", "label": "Making a picture"}, 0)
    assert run.feed(DONE, 1)[-1].text == "Saved to /data/files/fox.png"
    assert "saved to /data/files/fox.png" in "".join(Renderer().feed(DONE))
