"""The three permission points session 1b left open that change words only, never what is allowed.

3. A read under /etc looked like any other outside folder: the card now says it is a system folder.
4. A blocked local address showed the user only "Failed: execution_status=error": the step now says why.
5. A sandboxed command writing under /tmp "succeeded" and the file was gone: the result now says so.
(Evidence: echo-labs session-2026-12-12-1b/report-parts/07-permissions.md, "Left open on purpose".)
"""
from agent.lean import file_access, steps, terminal


def test_a_system_folder_is_named_on_the_read_card(monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/var/home/me")))
    assert file_access.describe_grant("/") == "Read files anywhere on this computer (read-only)"
    assert file_access.describe_grant("/var/home/me/Documents") == "Read files in /var/home/me/Documents (read-only)"
    assert file_access.describe_grant("/var/home/other") == "Read files in /var/home/other (read-only)"
    assert file_access.describe_grant("/run/media/me/USB") == "Read files in /run/media/me/USB (read-only)"
    assert file_access.describe_grant("/mnt/data") == "Read files in /mnt/data (read-only)"
    assert file_access.describe_grant("/var/log") == "Read files in /var/log, a system folder (read-only)"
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
    offline = REFUSED.format(code="dns_failed", text="Name or service not known")
    assert steps.summarize("safe_web_fetch", {"url": "https://en.wikipedia.org/"}, False, offline) == \
        "Failed: that address couldn't be looked up (it may not exist, or this PC may be offline)"
    fault = REFUSED.format(code="TimeoutError", text="timed out after 20s")
    assert steps.summarize("safe_web_fetch", {}, False, fault) == "Failed: timed out after 20s"
    assert steps.summarize("safe_web_fetch", {}, False, "execution_status=error\nresult_state=x\nno code here") == \
        "Failed: no code here"


def test_only_the_web_reader_maps_its_refusals():
    text = REFUSED.format(code="dns_failed", text="Name or service not known")
    assert steps.summarize("terminal", {}, False, text) == "Failed: execution_status=error"
    assert steps.summarize("file_read", {}, False, text) == "Failed: execution_status=error"


def test_other_failures_keep_their_first_line():
    assert steps.summarize("file_read", {}, False, "Error: Not found: /x doesn't exist") == "Failed: Not found: /x doesn't exist"


def test_a_sandboxed_write_under_tmp_is_explained():
    for command, path in (("echo hi > /tmp/a.txt", "/tmp/a.txt"), ("python make.py >> /tmp/log", "/tmp/log"),
                          ("curl -o /tmp/f.zip https://x", "/tmp/f.zip"), ("cp build/app /tmp/", "/tmp"),
                          ("mkdir -p /tmp/out && ls", "/tmp/out"), ("tar -xf a.tar -C /tmp/x", "/tmp/x"),
                          ("touch /tmp/marker", "/tmp/marker"), ("cd /tmp && echo hi > x", "/tmp/x"),
                          ("echo hi &> /tmp/both", "/tmp/both"), ("tar -czf /tmp/a.tgz src", "/tmp/a.tgz"),
                          ("make 2> /tmp/err.log", "/tmp/err.log"), ("echo hi >| /tmp/f", "/tmp/f"),
                          ("cd /tmp\necho hi > x", "/tmp/x")):
        note = terminal.tmp_note(command, "bwrap")
        assert note.startswith(f"Hint: {path} is already gone: in the sandbox, /tmp belongs to this one command"), command


def test_no_note_where_nothing_is_lost():
    """Reading /tmp, /tmp as a source, quoted text, heredoc bodies and comments: nothing written there."""
    for command in ("cat /tmp/a.txt", "ls /tmp", "ls -d /tmp", "grep -o '/tmp/[a-z]*' build.log", "echo '> /tmp/x'",
                    'echo "> /tmp/x"', "cp /tmp/a ./b", "mv /tmp/build ./out", "rsync -a /tmp/src/ ./dst/",
                    "unzip /tmp/a.zip -d ./x", "tar -xf /tmp/a.tar -C ./x", "ln -s /tmp/x ./link",
                    "git clone https://h/r ./r # see /tmp", "echo hi 2>/dev/null", "cat /tmpfoo", "tar -cf x.tar -C /tmp/src .",
                    "cat > README.md <<EOF\nmake > /tmp/log\nEOF", "python run.py 2>&1 | tee out.log", "echo x >&2"):
        assert terminal.tmp_note(command, "bwrap") == "", command


def test_only_the_linux_sandbox_empties_tmp():
    """The Docker sandbox is one long-lived container whose /tmp keeps files; on this PC /tmp is the real one; a project
    folder under /tmp is mounted on top of the sandbox's /tmp."""
    from pathlib import Path
    assert terminal.tmp_note("echo hi > /tmp/a.txt", "docker") == ""
    assert terminal.tmp_note("echo hi > /tmp/a.txt", "host") == ""
    assert terminal.tmp_note("cp a /tmp/demo/b", "bwrap", [Path("/tmp/demo")]) == ""
    assert terminal.tmp_note("cp a /tmp/other/b", "bwrap", [Path("/tmp/demo")]).startswith("Hint: /tmp/other/b")


def test_the_step_line_keeps_the_commands_output():
    output = "[ok · 0.0s · sandbox · /p]\nkept\n" + terminal.tmp_note("echo kept > /tmp/a", "bwrap")
    assert steps.summarize("terminal", {"command": "echo kept > /tmp/a"}, True, output) == "kept"   # as on main


def test_leaving_tmp_with_cd_home_drops_the_folder():
    """Second review, notes 1 and 2: cd ~ / cd "$HOME" leave /tmp; a quote open across lines is text, not commands."""
    for command in ("cd /tmp && cd ~ && echo hi > x", 'cd /tmp; cd "$HOME"; echo hi > x', "cd /tmp && cd && echo hi > x",
                    'git commit -m "Fix\nmkdir /tmp/x was wrong\nend"', "echo 'one\ncd /tmp\ntwo' && echo hi > x"):
        assert terminal.tmp_note(command, "bwrap") == "", command
    assert terminal.tmp_note('git commit -m "a\nb" && touch /tmp/after', "bwrap").startswith("Hint: /tmp/after")


def test_odd_homes_and_atomic_mounts_keep_their_labels(monkeypatch):
    """Second review, notes 3 and 4: Fedora Atomic's /mnt resolves to /var/mnt; a home of / labels nothing as home."""
    from pathlib import Path
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/var/home/me")))
    assert not file_access.system_folder("/var/mnt/data")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/")))
    assert file_access.system_folder("/etc") and file_access.system_folder("/var/log")
    assert not file_access.system_folder("/mnt/data")
