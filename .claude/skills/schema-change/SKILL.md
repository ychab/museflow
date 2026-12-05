---
name: schema-change
description: Changes the database schema of MuseFlow while in development - regenerates the single initial.py on a scratch database and writes the upgrade SQL the user runs on their own database, checked against a fresh schema. Use whenever a model, a column, a constraint, an index or an enum stored in the database changes.
---

The schema changes without migrations while `migrations/AGENTS.md` exists: read it first. This skill is its
procedure. The user's database is never touched: it holds their paid LLM results and their typed ratings, and it is
theirs to upgrade.

## 1. The models, then initial.py

Change the models (the rules: `museflow/infrastructure/adapters/database/AGENTS.md`). Then run
`.claude/skills/schema-change/scripts/regenerate.sh`: it builds `initial.py` again from the models, on a scratch
database of the container it drops after. Read `git diff migrations/`: besides the revision id and the date, only the
change you meant, nothing else. A difference you did not make is a model that drifted: stop and tell the user.

## 2. The upgrade SQL

Write the SQL that takes the schema of the base branch to the new one, in `.git/schema-change/upgrade.sql`, in one
transaction:

```sql
BEGIN;
-- the changes, in dependency order
UPDATE alembic_version SET version_num = '<the new revision id>';
COMMIT;
```

The traps PostgreSQL sets: a value added to an enum (`ALTER TYPE … ADD VALUE`) can't be used in the transaction that
adds it; a `NOT NULL` column on a filled table needs a default or a value for the existing rows; a unique constraint
and a unique index are two objects, dropped each its own way; the name of an enum type is its class name in lowercase.

When no SQL can keep the data (a value only a computation or an import gives back), say so: the user then resets, as
`migrations/AGENTS.md` says, and the PR names what the reset loses.

## 3. The check

Run `.claude/skills/schema-change/scripts/verify.sh .git/schema-change/upgrade.sql`: it builds the schema of the
base, applies the SQL, and compares its `pg_dump -s` with a fresh database built from `initial.py`. Fix the SQL until
`MATCH`. The one difference allowed is the position of an added column, which `ALTER TABLE` puts last: name it.

## 4. Hand over

Run the tests (`/pre-pr` runs them), then give the user the SQL: in the conversation, and in the PR body under
`## Schema`, with what the check left (`MATCH`, or the column positions). Never run it on their database: they
apply it themselves, e.g. `docker exec -i museflow-db psql -U museflow -d museflow -v ON_ERROR_STOP=1 < upgrade.sql`.

When the PR merges an integration branch into `main`, remind the user of the full reset `migrations/AGENTS.md` asks
for before it: the upgrade SQL is the way along the branch, the reset the proof at its end.
