# System design

The principles of system design, each taught through the MuseFlow code that applies it: a concept is easier to
remember anchored in code than read in the abstract. Every page answers in the same four parts: **the problem**, in
general terms; **the principle**, with the words the industry uses; **in MuseFlow**, with links to the code and the
pull requests; **at a larger scale**, what would change with many more users or data.

| Principle | In MuseFlow | Pull requests |
|---|---|---|
| [Short transactions and the unit of work](unit-of-work.md) | Every use case, one `async with uow:` block per step | [#46](https://github.com/ychab/museflow/pull/46) |
| [Idempotent writes](idempotent-writes.md) | The history import, the LLM usage, the OAuth tokens | [#245](https://github.com/ychab/museflow/pull/245) |
| [Leases and fencing tokens](leases-and-fencing-tokens.md) | One taste profile build at a time | [#246](https://github.com/ychab/museflow/pull/246) |

The section grows as the docs move here: retries, checkpoints, queues and the API come next (#285).
