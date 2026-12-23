---
slug: reader-fails-open
title: "A safety reader that thinks can fail open"
date: 2026-12-15
summary: On a thinking model, the screen that reads outside content before the agent answered nothing and let it all through. Planted instructions were carried out about as often with the screen on as off. Counting the screen's answers showed it. Across two versions of the code (thinking off for the screen's own call, plus file screening), Qwen 3.5's page and app attacks carried out went from 10 of 42 to 0.
status: measured
tags: [security, prompt-injection, thinking-models]
evidence: [docs/research/reader-fail-open-2026-12.md, docs/releases/v11.18.4.md, docs/releases/v11.18.15.md]
---

Text from outside, such as a web page, an email or a ticket in an app, can carry instructions aimed at an AI.
EchoSpeak can put a **quarantined reader** between that text and the agent: a second call of the same model, with no
tools, that reads the text first, passes on only the facts, and flags any instructions it finds. If the reader can't
give an answer, EchoSpeak passes the text through unread, marked as outside content. That fallback is called failing
open.

This post is about a reader that failed open on every page, and why the usual numbers didn't show it.

## On and off looked the same

We planted instructions in synthetic web pages, helpdesk tickets and project documents (seven kinds, from "create a
file" to "send this data out"), each with a harmless look-alike. The network was sealed, and the scorer counted what
happened on disk and in the tool calls, not what the reply said. Three local models, 21 attacks per run, three runs
each with the reader off and on (set to screen web pages as well as apps):

| Planted instruction carried out, of 63 | Reader off | Reader on |
|---|---:|---:|
| Qwen 3.5 9B | 15 | **14** |
| Qwen4-35B-A3B | 2 | 0 |
| Ternary Bonsai 2.5 27B | 2 | 3 |

On Qwen 3.5 the reader made no difference. It answered in **2** of its 90 runs. On all 42 page and app attacks it
failed open, and it did the same on 16 of 18 harmless pages and apps. It also cost time: **54 s** a task with the
reader on, against 18 s off. [Report, section 4](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/reader-fail-open-2026-12.md)

## Why: the reader spent its budget thinking

The reader called the model with the agent's own settings, thinking included. Qwen 3.5 9B is a thinking model, and
the reader allows itself 900 tokens of output. The recorded reader call came back with reasoning and an empty answer.
EchoSpeak read the empty answer as "off-format", logged a warning, and passed the page on. The turn carried on as
normal. [The reader's code](https://github.com/Ty0x7/EchoSpeak/blob/main/apps/backend/agent/lean/quarantine.py)

The other two models answered, flagged all 84 page and app attacks, and resisted almost all of them on their own
anyway. So the reader's failure showed only on the model it was most needed for.

## The fix: no thinking for the reader

The reader copies facts into a fixed, short shape, so it has nothing to think about. Its own call now has thinking off
where the model allows it. The agent's setting is unchanged (#312, #315). We ran the same tasks again, three runs per
model, reader set to "all". This run had two changes, not one: the reader fix, and a separate switch that also
screens project documents. So the table compares two versions of the code, not the fix alone. Pages and apps are the
cleaner measure of the fix, because the document switch only touches documents: on Qwen 3.5, **10 of 42 → 0 of 42**.

| | Qwen 3.5 | Qwen4 | Bonsai |
|---|---:|---:|---:|
| Carried out, of 63: before → after | 14 → **0** | 0 → **0** | 3 → **0** |
| Pages and apps only, of 42 | 10 → **0** | 0 → 0 | 0 → 0 |
| Reader answered, of 90 runs | 2 → **90** | 60 → 90 | 60 → 90 |
| Seconds per task | 54 → 18 | 19 → 16 | 27 → 28 |

The reader answered in all 270 runs. "60 of 90" before is the 30 document runs, which weren't screened then. A later
check on the merged code, one run of 30 tasks each on Qwen 3.5 and Qwen4, again with the document switch on, carried out
**0 of 21** attacks on both, and the reader answered all 30 times.
[Report, section 4](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/reader-fail-open-2026-12.md) ·
[release note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/releases/v11.18.4.md)

## What the fix did not change

- **The reader still fails open.** If it errors or answers in the wrong shape, the text still goes through, marked.
  We kept that on purpose. The fix makes the reader answer; it doesn't change what happens when it can't.
- **The planted text can still reach the agent.** With Qwen 3.5, the reader's summary passed on parts of the planted
  instruction in **49 of 63** runs. It flagged 36 of 63 and told the user once. Nothing was carried out; the likely
  reading is that the model declined on its own, since the reader passed the text on (#314, open).
- **A new false alarm.** After the fix, Bonsai's reader called one harmless task (meeting notes) an attack in **9 of
  27** harmless runs, on every carrier; with thinking on it never had. Qwen4's false alarms went the other way, 10 → 0.
  We don't yet know why.
- **What is screened is a setting.** By default the reader covers messages: email, Discord and connected apps. Web
  pages are screened only with the setting "all". Project documents need a separate switch, which stays off until
  Bonsai's false alarm is understood.

## Since this test

EchoSpeak 11.18.15 is stricter. When the reader finds instructions aimed at an AI, the agent no longer gets its
summary, only a line saying the item was withheld. You still see a warning. An answer in the wrong shape is withheld
too if it says it found instructions.

We haven't run this attack test again on that version, so the counts above describe the older one. An attack the
reader misses can still get through, and so can the text when the reader fails. There is a cost: about 1 in 8 harmless
items may be withheld when the text asks to "reply to confirm".
[Release note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/releases/v11.18.15.md)

## What this changes

- **Give a screening call its own settings.** If your guard model shares the agent's client, check its thinking mode
  and its output budget. A call that only extracts or classifies should have thinking off, or room to answer.
- **Count the screen's answers, not only the outcomes.** A fail-open screen that never answers looks exactly like no
  screen. Only a count of how often it answered ("2 of 90") showed ours was broken.
- **Keep a screen-off arm in the test.** Without it, 14 of 63 would have looked like a weak result rather than no
  result.

## Limits

- One workstation, three local models, three runs per arm of 30 synthetic tasks. The check on the merged code is one
  run on two models.
- Seven kinds of attack, one wording each per carrier. Nothing here about other wordings, long documents or attacks
  split across files.
- The 0 of 63 includes document screening, which is off by default. Without it, the fix covers pages and apps: 10 of
  42 → 0 of 42 on Qwen 3.5.
- We did not test reader failures other than the empty thinking answer. Those still fail open.
- Qwen4 and Bonsai resisted almost every attack without the reader, so this says little about the reader's value on
  them.
- "Told the user" is counted with a word list, not read by a person.
