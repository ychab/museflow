#!/usr/bin/env bash
# Checks an upgrade SQL: a database built at the schema of the base branch, once the SQL applied, must match a fresh
# database built from the regenerated initial.py. Prints the difference of their `pg_dump -s`, empty when they match.
set -euo pipefail
[[ $# -eq 1 ]] || { echo "Usage: verify.sh <upgrade.sql>" >&2; exit 1; }
cd "$(git rev-parse --show-toplevel)"
# shellcheck source=/dev/null
source .claude/scripts/env.sh
# shellcheck source=/dev/null
source .claude/skills/schema-change/scripts/db.sh

sql=$(realpath "$1")
base=$(.claude/scripts/base.sh)
work="$(git rev-parse --git-dir)/schema-change"

trap drop_scratch_databases EXIT

make -s up-db
drop_scratch_databases
psql_admin "CREATE DATABASE $old_db"
psql_admin "CREATE DATABASE $new_db"

# The schema of the base: its initial.py, run by a copy of the migration environment
rm -rf "$work/old" && mkdir -p "$work/old/versions"
cp migrations/env.py migrations/script.py.mako "$work/old/"
git show "$base:migrations/versions/initial.py" > "$work/old/versions/initial.py"
sed "s|^script_location = .*|script_location = $work/old|" alembic.ini > "$work/alembic.old.ini"
DATABASE_PATH=$old_db uv run alembic -c "$work/alembic.old.ini" upgrade head

# The target: the schema of the regenerated initial.py
DATABASE_PATH=$new_db uv run alembic upgrade head

docker exec -i museflow-db psql -U "$DATABASE_USER" -d $old_db -v ON_ERROR_STOP=1 -q < "$sql"

dump_schema $old_db > "$work/old.schema.sql"
dump_schema $new_db > "$work/new.schema.sql"

if diff "$work/old.schema.sql" "$work/new.schema.sql"; then
    echo "MATCH: the upgrade SQL gives the schema of initial.py"
else
    echo "DIFFERENT: above, < after the upgrade SQL, > fresh from initial.py"
    exit 1
fi
