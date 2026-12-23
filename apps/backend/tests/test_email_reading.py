"""Reading mail leaves it as it was, and a mail server that stops answering doesn't hold the turn. No real mail server."""

from __future__ import annotations

import imaplib
import smtplib
from types import SimpleNamespace

import pytest

from agent import tools
from agent.lean.toolbox import Toolbox

RAW = (b"From: Ann <ann@example.com>\r\nSubject: Lunch\r\nDate: Mon, 21 Dec 2026 10:00:00 +0000\r\n"
       b"Message-ID: <1@example.com>\r\nContent-Type: text/plain\r\n\r\nNoon works for me.\r\n")


class Mailbox:
    """An IMAP server's side of the rules: RFC 3501, 6.3.1 (SELECT), 6.4.2 (CLOSE) and 6.4.5 (FETCH)."""

    def __init__(self) -> None:
        self.seen: set[bytes] = set()
        self.messages = {b"1": RAW, b"2": RAW}
        self.deleted = {b"2"}                       # marked for deletion in another mail program, not removed yet
        self.timeouts: list[object] = []
        self.readonly = False
        self.before: list[object] = []              # what the server sends ahead of the message

    def connect(self, host, port, *args, timeout=None, **kwargs):
        self.timeouts.append(timeout)
        return self

    def login(self, user, password):
        return "OK", [b""]

    def select(self, mailbox="INBOX", readonly=False):
        self.readonly = readonly
        return "OK", [b"2"]

    def search(self, charset, *criteria):
        ids = [i for i in self.messages if "UNSEEN" not in criteria or i not in self.seen]
        return "OK", [b" ".join(ids)]

    def fetch(self, ids, parts):
        if "PEEK" not in parts and not self.readonly:
            self.seen.add(ids)
        return "OK", [*self.before, (b"%s (BODY[] {%d}" % (ids, len(RAW)), self.messages[ids]), b")"]

    def close(self):
        if not self.readonly:
            for i in self.deleted:
                self.messages.pop(i, None)
        return "OK", [b""]

    def logout(self):
        return "BYE", [b""]


class Outgoing:
    """An SMTP server that takes the message, or stops answering while it is being sent."""

    def __init__(self) -> None:
        self.sent: list[object] = []
        self.timeouts: list[object] = []
        self.hangs = False

    def connect(self, host, port, timeout=None):
        self.timeouts.append(timeout)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self): ...
    def starttls(self): ...
    def login(self, user, password): ...

    def send_message(self, msg):
        self.sent.append(msg)
        if self.hangs:       # what smtplib raises when its socket times out waiting for the reply
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed: timed out")


@pytest.fixture
def mail(monkeypatch):
    from config import config

    for name, value in {"allow_email": True, "email_username": "me@example.com", "email_password": "x"}.items():
        monkeypatch.setattr(config, name, value, raising=False)
    inbox, out = Mailbox(), Outgoing()
    monkeypatch.setattr(imaplib, "IMAP4_SSL", inbox.connect)
    monkeypatch.setattr(imaplib, "IMAP4", inbox.connect)
    monkeypatch.setattr(smtplib, "SMTP", out.connect)
    monkeypatch.setattr(tools.time, "sleep", lambda _s: None)
    return SimpleNamespace(inbox=inbox, out=out)


CALLS = [
    ("email_read_inbox", {"count": 5}),
    ("email_read_inbox", {"count": 5, "unread_only": True}),
    ("email_search", {"query": "lunch"}),
    ("email_get_thread", {"message_id": "<1@example.com>"}),
    ("email_reply", {"message_id": "<1@example.com>", "body": "See you there."}),
]


@pytest.mark.parametrize("name, args", CALLS)
def test_looking_at_mail_changes_nothing_in_the_mailbox(mail, name, args):
    output = getattr(tools, name).invoke(args)
    assert "Lunch" in output                                   # it still reads the message
    assert mail.inbox.seen == set()
    assert set(mail.inbox.messages) == {b"1", b"2"}


@pytest.mark.parametrize("name, args", CALLS)
def test_a_flag_line_ahead_of_the_message_is_skipped(mail, name, args):
    mail.inbox.before = [b"1 (FLAGS (\\Recent))"]
    assert "Lunch" in getattr(tools, name).invoke(args)


def test_a_reply_to_a_message_that_cannot_be_read_says_so(mail, monkeypatch):
    monkeypatch.setattr(mail.inbox, "fetch", lambda ids, parts: ("OK", [None]))
    output = tools.email_reply.invoke({"message_id": "<1@example.com>", "body": "Yes."})
    assert output == "Email reply failed: the original email couldn't be read" and not mail.out.sent


def test_unread_mail_is_still_unread_the_second_time(mail):
    first, second = (tools.email_read_inbox.invoke({"unread_only": True}) for _ in range(2))
    assert first == second and "Noon works for me." in second


@pytest.mark.parametrize("tls", [True, False])
def test_every_mail_connection_has_a_timeout(mail, monkeypatch, tls):
    from config import config

    monkeypatch.setattr(config, "email_use_tls", tls, raising=False)
    tools.email_reply.invoke({"message_id": "<1@example.com>", "body": "Yes."})
    tools.email_send.invoke({"to": "ann@example.com", "subject": "Hi", "body": "Hello."})
    assert len(mail.inbox.timeouts) == 1 and len(mail.out.timeouts) == 2
    assert all(t and 5 <= t <= 60 for t in mail.inbox.timeouts + mail.out.timeouts)


def test_a_mail_server_that_never_answers_is_a_failure_with_a_reason(mail, monkeypatch):
    def silent(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", silent)
    assert tools.email_read_inbox.invoke({}) == "Email read failed: timed out"


@pytest.mark.parametrize("name, args", [
    ("email_send", {"to": "ann@example.com", "subject": "Hi", "body": "Hello."}),
    ("email_reply", {"message_id": "<1@example.com>", "body": "Yes."}),
])
def test_an_email_that_may_have_gone_out_is_not_reported_as_plainly_failed(mail, name, args):
    """The timeout can fire after the server took the message: sent again, it would arrive twice."""
    box = Toolbox(toolsets=["none"], session_id="t")
    box.entries = {name: SimpleNamespace(origin="native", func=getattr(tools, name), project_ids=(), session_ids=())}
    mail.out.hangs = True
    result = box.run(name, args)
    assert not result.ok and result.uncertain and "may have been sent" in result.output
    mail.out.hangs = False
    assert box.run(name, args).ok
