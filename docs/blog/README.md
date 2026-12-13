# EchoSpeak Research

The public site uses `#/research` for the index and `#/research/<slug>` for articles. GitHub Pages serves the site under `/EchoSpeak/`. [Research index](https://ty0x7.github.io/EchoSpeak/#/research)

## Article sources

- [Why we build for an 8 GB graphics card](../../apps/web/content/research/2026-11-27-accessible-hardware.md)
- [Same model, better harness: what software changed](../../apps/web/content/research/2026-11-27-same-model-better-harness.md)
- [Running a 27B model on an 8 GB GPU](../../apps/web/content/research/2026-11-27-bonsai-27b-on-8gb.md)
- [Evidence-based execution: why completion claims need verification](../../apps/web/content/research/2026-11-27-evidence-based-execution.md)
- [How we evaluate EchoSpeak](../../apps/web/content/research/2026-11-27-research-methodology.md)

The site loads Markdown files from `apps/web/content/research/` at build time. Front matter supplies `slug`, `title`, `date`, `summary`, `status`, `tags`, and `evidence`. Status values are `verified`, `measured`, `negative`, `hypothesis`, `method`, and `philosophy`. Put repository-relative paths to public reports in `evidence`. The site links those paths to the `main` branch. [Post loader](../../apps/web/src/site/research/posts.ts)

## Local preview and publication

From `apps/web`, build with `npm run build:site` and serve the result with `npm run preview:site`. The local Research index is at `http://localhost:5175/EchoSpeak/#/research` with the default configuration. [Website configuration](../../apps/web/vite.site.config.ts)

The Website workflow runs on pushes to `main` that touch `apps/web` or the workflow file, and can also be dispatched manually. Its deploy job runs when Pages is enabled. Changes under `apps/web/content/research/` are subject to the repository's publication approval. [Website workflow](../../.github/workflows/website.yml) · [Engineering workflow](../engineering-prompt.md)
