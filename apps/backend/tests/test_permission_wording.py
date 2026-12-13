"""The three permission points session 1b left open that change words only, never what is allowed.

3. A read under /etc looked like any other outside folder: the card now says it is a system folder.
4. A blocked local address showed the user only "Failed: execution_status=error": the step now says why.
5. A sandboxed command writing under /tmp "succeeded" and the file was gone: the result now says so.
(Evidence: echo-labs session-2026-12-12-1b/report-parts/07-permissions.md, "Left open on purpose".)
"""
from agent.lean import file_access, steps, terminal


def test_a_system_folder_is_named_on_the_read_card():
    assert file_access.describe_grant("/etc") == "Read files in /etc, a system folder (read-only)"
    assert file_access.describe_grant("/usr/share/doc") == "Read files in /usr/share/doc, a system folder (read-only)"
    assert file_access.describe_grant("/home/me/Documents") == "Read files in /home/me/Documents (read-only)"
    assert not file_access.system_folder("/etcetera") and not file_access.system_folder("/home/me/etc")


def test_the_grant_key_does_not_change():
    """Only the words change: an Allow given before still covers the same folder."""
    from pathlib import Path
    assert file_access.grant_key(Path("/etc")) == "read:/etc"            # as on main (callers pass a resolved path)


REFUSED = "execution_status=error\nresult_state=insufficient_evidence\nsafe_fetch_error={code}: {text}"


def test_a_refused_page_fetch_says_why():
    local = REFUSED.format(code="destination_not_public", text="Local destinations are not allowed")
    assert steps.summarize("safe_web_fetch", {"url": "http://127.0.0.1:9/"}, False, local) == \
        "Failed: this PC and local network addresses are never read by the web reader"
    port = REFUSED.format(code="port_not_allowed", text="Only standard HTTP/HTTPS ports are allowed")
    assert steps.summarize("safe_web_fetch", {}, False, port) == "Failed: the web reader opens only standard web ports (80 and 443)"
    # This PC on an odd port fails the port rule first; the step names the reason that matters.
    assert steps.summarize("safe_web_fetch", {"url": "http://127.0.0.1:8099/x"}, False, port) == \
        "Failed: this PC and local network addresses are never read by the web reader"
    assert steps.summarize("safe_web_fetch", {"url": "http://192.168.1.4:8080/"}, False, port).endswith("never read by the web reader")
    assert steps.summarize("safe_web_fetch", {"url": "https://example.com:8443/"}, False, port).endswith("(80 and 443)")
    other = REFUSED.format(code="privacy", text="Private mode is on: nothing leaves this PC")
    assert steps.summarize("safe_web_fetch", {}, False, other) == "Failed: Private mode is on: nothing leaves this PC"
    assert "execution_status" not in steps.summarize("safe_web_fetch", {}, False, local)


def test_other_failures_keep_their_first_line():
    assert steps.summarize("file_read", {}, False, "Error: Not found: /x doesn't exist") == "Failed: Not found: /x doesn't exist"


def test_a_sandboxed_write_under_tmp_is_explained():
    for command in ("echo hi > /tmp/a.txt", "python make.py >> /tmp/log", "curl -o /tmp/f.zip https://x",
                    "cp build/app /tmp/", "mkdir -p /tmp/out && cd /tmp/out", "tar -xf a.tar -C /tmp/x",
                    "pytest --output=/tmp/report", "touch /tmp/marker"):
        assert terminal.tmp_note(command, "sandbox").startswith("Note: /tmp in the sandbox belongs to this one command"), command


def test_reading_tmp_or_running_on_this_pc_gets_no_note():
    for command in ("cat /tmp/a.txt", "ls /tmp", "grep x /tmp/log", "echo /tmp", "python -c 'print(1)'",
                    "cat /tmp/es-proc-ab12.exit"):
        assert terminal.tmp_note(command, "sandbox") == "", command
    assert terminal.tmp_note("echo hi > /tmp/a.txt", "host") == ""
