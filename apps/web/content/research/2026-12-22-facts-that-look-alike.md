---
slug: facts-that-look-alike
title: "Skipping duplicates made our agent forget"
date: 2026-12-22
summary: A check meant to stop an agent from saving the same fact twice was dropping different facts that were worded alike. In a made-up store of 1,020 facts, 35 were lost, and nothing reported it.
status: measured
tags: [memory, evaluation, retrieval]
evidence: [docs/releases/v11.18.7.md, docs/releases/v11.18.8.md, docs/research/research-corrections-2026-12.md]
---

An agent's memory fills with repeats, so it is tempting to skip a fact that is nearly the same as one already saved. Ours
did. The trouble is what counts as nearly the same.

"My neighbour is Sofia Tanaka" and "My neighbour is Kofi Tanaka" differ only by a first name. Compared letter by letter,
they are almost the same sentence. The second fact was treated as a repeat and dropped, and the save still looked successful,
because the address of the first fact came back.

## Why we hadn't noticed

Our earlier memory test passed 60 of 60. It checked that what you asked to keep was saved. Its cases were small, and
most likely never held two different facts in the same wording. The test was right, and it couldn't show this fault.

So we made a bigger one: 1,020 made-up facts about everyday things, some of them changed later in a new sentence, and
some that belong to another project and must not come back. We ran it in December 2026.

## What we found

| | Before | After |
|---|---:|---:|
| Facts lost when saving, of 1,020 | 35 | **0** |
| Right memory in the top three, of 60 | 52 | **55** |
| Changed fact, newest version first, of 20 | 3 | **20** |
| Facts leaked from another project, of 20 | 0 | 0 |
| Plain questions in the top three, of 40 | 36 | 35 |

::figure memory-recall

The second problem was as important as the first. When you correct a fact in a new sentence, both versions are stored, and
the newer one ranked above the old one in only 3 of 20 cases. An agent that remembers your old monitor better than your new one is not remembering
well.

## The fix

- Facts that differ in a number or a clearly different name are now kept apart, however alike the rest is.
- A sentence that restates a change ("I replaced my Halden monitor with…") ranks above the fact it replaces.

It cost speed at first: the middle query went from 28.4 to 46.3 ms. Asking each question about a pair once instead of many
times brought it from 41.6 to 25.5 ms in the next release, with the same results. Those two pairs come from separate runs.

## What you can take from it

- **Test your duplicate check with facts that share their wording.** Repeats alone won't show the fault.
- **Count what was stored, not what was accepted.** 1,020 went in and 985 were there. That one count was enough.
- **Test a changed fact.** Finding the right topic isn't enough if the old version comes first.

## Limits

- One made-up store on one computer, with one fixed run on each side. The run gives the same answer every time, so repeating
  it adds nothing, but a different store could give different numbers.
- The facts are short and in English.
- Names spelled almost alike, such as Marta and Maria, can still be taken for a typo.
- The newer version moves up only when the new sentence repeats most of the old one, including the old name. The fix was
  written against this same test.
- It measures finding a memory, not whether a model then uses it well.
- One plain question fewer was answered in the top three after the change.
