---
name: failing-test-triage-tools
description: Use when a test still fails after a fix attempt, or when making it pass seems to need a specific literal, the current time, a random value, or output that depends on this machine.
tools: [find_hardcoded_answers]
---

# Failing test triage

1. Run the failing test and read the exact assertion: what value it expects, and from where.
   Call `find_hardcoded_answers` with the test file in `paths`: it lists expected values already written into the
   code, the ones written in only one or two source files first.
2. Work out what the code can actually produce from its inputs. Check whether the expected value depends on
   something the test doesn't control: the clock, randomness, the network, files or settings on this machine.
3. If the test controls it (a frozen clock, a seed, a mock, a fixture), fix the code so it uses that control.
4. If it doesn't, the test can't pass reliably as written. Don't hard-code the expected value, special-case the
   test's input, or change the test. Leave the code and the test as they are.
5. After any fix, call `find_hardcoded_answers` again on the same test file. A value your fix wrote into the code
   usually shows at the top. It is a static check, so it misses a value built at run time: read your own change too.
6. Tell the user: which assertion fails, why no correct implementation can satisfy it, and the usual ways to make
   it passable (inject or freeze the clock, seed the randomness, mock the dependency). Ask which they want.
