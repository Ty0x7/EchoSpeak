# Publishing rules

What goes on the EchoSpeak website, and what has to be true first. The short form is in the
[engineering workflow](engineering-prompt.md#publishing); this page adds the reasons and the checklist.

Names: **Echo** is the brand. **EchoSpeak** is the harness (the app, the CLI and the backend). **Echo Research** is
the research section of the EchoSpeak website. **EchoBench** is the benchmark.

Publishing is the owner's decision. An engineering agent prepares the page in a pull request and stops there.

## 1. The Echo Research bar

A finding is published in Echo Research only if it passes all four tests.

| Test | It passes when | It fails when |
|---|---|---|
| **New** | It isn't already well known. | It restates something any practitioner would expect, or something we already published. |
| **Useful** | Someone building or running local models could act on it: a setting to copy, a mistake to avoid, a method to reuse. | It describes our product, our plans or our reasons. |
| **Measured** | It has numbers, a method, and enough runs for the claim it makes. | It rests on one run, an anecdote, or a difference smaller than the run-to-run spread. |
| **Honest** | It states what was not tested: which models, how many runs, which machine, what could not be re-checked. | It leaves the reader to assume more than was measured. |

Two more rules:

- **A negative result qualifies when it changes what people should do.** "A 9B model never opened the written
  procedure in 182 requests" is worth publishing. "We tried a setting and saw no clear difference in three runs" is
  not, until there are enough runs to say there is no difference.
- **Discovering something is not by itself a reason to publish it.** Most findings belong in a report under
  `docs/research/`, an issue, or a release note.

### Labels

A post carries one of the site's status labels, and the label has to match the evidence.

| Label | Use it when |
|---|---|
| Measured on one machine | The default for our work: one workstation, the runs and tasks stated. |
| Verified finding | Confirmed by two different kinds of check **and** repeated on more than one model or by an independent party. |
| Negative result | Something we expected to work did not, with enough runs to say so. |
| Method | How we work. No result is claimed. |

A statement of purpose, a plan or a hypothesis with no experiment scheduled is not research. It goes on a project
page.

### Checklist before proposing a post

Fill this in, in the pull request that proposes the post.

```text
Finding, in one sentence:
New: what was known before, and how this differs:
Useful: who can act on it, and what they would do:
Measured: models, tasks, runs per task, machine, code revision:
Honest: what was not tested; what cannot be re-checked:
Label proposed, and why that one:
Every number -> the committed file and line that contains it:
Raw runs kept at (local path), checked present on (date):
Owner approval to publish: (the owner fills this in)
```

### Drafts

A proposed post goes in `apps/web/content/research/drafts/`, with `draft: true` in its front matter. The site reads
only `apps/web/content/research/*.md`, so a draft is not listed, has no address and is not in the built site, even
after its pull request merges. The file itself is public in the GitHub repository once merged (and on its branch
before that), because [Ty0x7/EchoSpeak](https://github.com/Ty0x7/EchoSpeak) is a public repository: only the website
hides it. Publishing it, on the owner's yes, is moving the file up one folder and removing the
`draft` line. `src/site/research/posts.test.ts` checks that no draft is reachable. (`listed: false` is different: that
page is published at its address, only left out of the list.)

A launch page that is not released yet follows the same rule. It lives in `apps/web/src/site/launch/drafts/` and is
built only when the site is built with `VITE_SITE_DRAFTS=1`, which the Website workflow never sets. So it is not
linked, has no address and is not in the published site, even after its pull request merges. To read it on your own
computer, from `apps/web`: `VITE_SITE_DRAFTS=1 npx vite --config vite.site.config.ts`, then open
`#/releases/12.0.0`. Publishing it, on the owner's yes, is moving the page out of `drafts/` and giving it a route in
`SiteApp.tsx`. `src/site/launchDrafts.test.ts` checks that nothing on the site reaches a draft.

## 2. Four kinds of content, kept separate

| Kind | What it is | Where it goes | What it must not become |
|---|---|---|---|
| **A small update** | A patch or minor version: fixes, small features. | A few lines in the changelog (`CHANGES.md`) and its note under `docs/releases/`. | A launch page or a research post. |
| **A major release** (such as 12.0.0) | A finished product step that changes what a new user gets. | Its own visual launch page, with the download at the bottom. | A changelog entry with a banner. |
| **A model release** | A model we publish or newly support as a first-class choice. | Its own page: what it is, what it needs, how it was measured. | Part of a harness release. A model release is never merged with a harness release. |
| **Research** | A finding that passes the bar above. | Echo Research. | A release announcement. |

**A release is not automatically research.** A release may link to a research post, and a research post may name the
version it measured. Neither stands in for the other.

When one piece of work produces more than one kind (a new model setting and a measured finding about it, for
example), write each as its own page and link them.

### Updates and the front page

Each update is one file in `apps/web/content/updates/`: its kind, address (`slug`), name, title, date, full record,
picture (`art`), summary and status in the header, and the text below in `## ` sections. It gets its own page at
`#/updates/<slug>` and a place on the Updates page. A line `::scene name` puts an animated picture in the text
(`src/site/scenes/Scenes.tsx`). An optional `headline` is a few words cut from the title, used as its heading.

- **The Updates page** lists updates and research findings together, newest first, with a filter for each kind. Each
  opens its own page, so the four kinds above stay separate. A method page is not listed as news.
- **The release log** below it has one line for every release since 11.18.0 (`src/site/updates/history.ts`), linked to
  its note. Most releases need only this line. Write an update page when a release changes what someone can do.
- **The front page** shows the newest item, then the newest of each other kind. Nothing else needs editing.
- **The status line comes before the details** and says where it can be used and what was not checked.

The full record of a harness update is its note under `docs/releases/`; of a model, its page under
`docs/local-models/`; of a major release, its launch page.

A release does not change the site by itself, because a version bump never republishes it. After a release, add its
line to the release log, and its page if it earns one, in a website pull request. The owner merges it like any other
website change. The log may lag behind the changelog, but a test fails when it skips a release.

### EchoBench

The EchoBench page (`#/echobench`) explains the benchmark. It is a project page, not a finding, so the Research page
links to it apart from the list of findings. Its words are in `apps/web/src/site/bench/echobench.ts`. Its examples are
invented: never describe a real task there.

It says "Not run yet" until there are results. To add them, commit the scorer's output
(`scripts/echobench_v2_score.py`) as a report under `docs/research/`, then paste each model's line from its "By tier"
table into `apps/web/src/site/bench/results.ts`. The page reads the counts from that line and links each one to the
report. A test fails when the report does not hold the line or its counts do not add up.

## 3. One rule across all four

**Every number on any page links to its evidence.**

- The link goes to a committed file in this repository that contains that number: a report under `docs/research/`,
  a model page under `docs/local-models/`, a release note. A link to an unmerged branch does not count.
- A number in a chart or in a summary line follows the same rule as a number in the text.
- If the raw runs behind a number are no longer available, the page says so next to the number or in its limits.
- A number with no evidence is removed, or the sentence says it was not measured.
- On the front page, in an update and on a launch page, a number's link names the file and quotes the words of it that hold the
  number: `[47 sandbox tests](docs/releases/v11.18.14.md "47 sandbox tests pass")`. The page shows the quote when
  the link is pointed at. A test (`apps/web/src/site/evidence.test.ts`)
  fails when a number stands outside a link, when the file is missing or no longer says the quoted words, or when
  the number is not in the quote as a whole number. So editing a quoted sentence in a report or a release note
  fails the test until the page's claim is read again and its quote updated.
- The test cannot tell whether the sentence on the page says the same thing as the quote. A person still reads
  each claim against its quote.

The December 2026 audit of the first five posts ([PR #294](https://github.com/Ty0x7/EchoSpeak/pull/294), which adds
`docs/research/research-audit-2026-12.md`) is the worked example: it found two rates recorded only on an unmerged branch, four statements with no
recorded measurement, and raw runs that were no longer on the research machine.
