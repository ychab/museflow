# Sourced by the scripts of /schema-change: the scratch databases they build in the container, never the user's.
old_db=museflow_schema_old
new_db=museflow_schema_new

# A drop of a database that is not there is the normal case: its notice is noise
psql_admin() {
    docker exec -e PGOPTIONS=--client-min-messages=warning museflow-db \
        psql -U "$DATABASE_USER" -d postgres -qc "$1"
}

drop_scratch_databases() {
    psql_admin "DROP DATABASE IF EXISTS $old_db"
    psql_admin "DROP DATABASE IF EXISTS $new_db"
}

# Comments, blank lines and the random token of `\restrict` differ between any two dumps
dump_schema() {
    docker exec museflow-db pg_dump -U "$DATABASE_USER" -s "$1" \
        | grep -v -e '^--' -e '^\\restrict' -e '^\\unrestrict' \
        | sed '/^$/d'
}
