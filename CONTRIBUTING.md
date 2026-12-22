# Contributing to EchoSpeak

Thanks for helping. Small, focused changes with a clear check are the easiest to accept.

## Report a bug

[Open an issue](https://github.com/Ty0x7/EchoSpeak/issues/new/choose) with:

- what you did, what you expected and what happened;
- your version (`echospeak --version`, or **Settings › About**), Linux distribution and model;
- the smallest steps that show it again.

Remove keys, private messages and personal file names from logs and screenshots first. For a security problem, see [SECURITY.md](SECURITY.md).

## Change something

1. For anything bigger than a small fix, open an issue first so we can agree on the approach.
2. Branch from `main` and keep one topic per pull request.
3. For a bug, add a test that fails before your fix and passes after it.
4. Run the tests for the part you changed.
5. In the pull request, say what changed for the user, how you checked it, and what you didn't check.

## Run the tests

| Part | Commands |
|---|---|
| Backend | `cd apps/backend`, then `python -m pytest -q tests/test_<area>.py` |
| Terminal | `cd apps/terminal`, then `python -m pytest -q tests` |
| Web and website | `cd apps/web`, then `npm run check` |

GitHub runs the backend and terminal tests on every pull request to `main`, and the website's tests when website or docs files change. It doesn't run `npm run check`, so run that yourself. The backend tests need Python 3.12, the packages in `apps/backend/requirements.txt` and `pytest`. The [user guide](docs/GUIDE.md#from-source) covers setting up from source.

## Things to know

- **Safety comes first.** A change must not let Echo act without an approval it asks for today.
- **Claims need evidence.** Numbers in docs and on the website link to the file they came from.
- **The website publishes from `main`.** Merging a change to its pages or posts puts it live, so say so in the pull request.
- The maintainers' full process is in the [engineering workflow](docs/engineering-prompt.md). You don't need it for a first contribution.

By contributing, you agree that your work is shared under the [MIT License](LICENSE).
