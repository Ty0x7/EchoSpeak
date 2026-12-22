# Security policy

EchoSpeak runs commands and edits files on your computer, so we take security reports seriously.

## Report a problem

Please don't post the details in a public issue.

1. Open the repository's [Security tab](https://github.com/Ty0x7/EchoSpeak/security) and choose **Report a vulnerability**. Only the maintainers can read it.
2. If that button isn't there, open an issue that says only that you have a security report. Leave out how it works. We'll arrange a private way to talk.

Include your version, what an attacker could do, and the steps that show it. Remove your own keys and private data first.

## What we especially want to hear about

- An action that should ask for approval and doesn't.
- A sandboxed command that changes files outside the attached project, reads your credentials, or reaches the network without approval.
- Text on a web page, in an email or in a file that makes Echo act against you.
- Keys, tokens or private messages that leave your computer or show up in logs.

## Supported versions

EchoSpeak is in active development. Fixes go into the newest version on `main`; older versions don't get separate fixes.
