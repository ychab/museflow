#!/usr/bin/env bash
# Regenerates migrations/versions/initial.py from the models, on a scratch database of the container: the user's
# database is never touched, whatever schema it holds.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
# shellcheck source=/dev/null
source .claude/scripts/env.sh
# shellcheck source=/dev/null
source .claude/skills/schema-change/scripts/db.sh

trap drop_scratch_databases EXIT

make -s up-db
drop_scratch_databases
psql_admin "CREATE DATABASE $new_db"

rm -f migrations/versions/initial.py
DATABASE_PATH=$new_db uv run alembic revision --autogenerate -m initial
mv migrations/versions/*_initial.py migrations/versions/initial.py
# Alembic leaves trailing spaces ("Revises: "), which the pre-commit hook would strip and abort the commit for
sed -i 's/[[:space:]]*$//' migrations/versions/initial.py

echo "Regenerated: $(grep -m1 '^revision' migrations/versions/initial.py)"
