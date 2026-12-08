# Database adapter rules

Rules for the models and repositories under `museflow/infrastructure/adapters/database/`, on top of the root
`AGENTS.md`. Schema changes: `migrations/AGENTS.md`.

- **Models** (canonical: `database/models/track.py`):
  - A schema change never adds a migration while in development: follow `migrations/AGENTS.md`.
  - `MappedAsDataclass` + `Base`; `id`, `created_at`, `updated_at` come from mixins (`init=False`).
  - The class is `<Entity>Model` (`TrackModel`), imported under that name, never an alias.
  - The table is `museflow_<theme>[_<object>]`, singular and named after its row, the theme from the closed list of
    [Naming](../../../../AGENTS.md#naming) (`museflow_track_play`, `museflow_provider_auth_token`): whoever reads
    only the database sees the features in its list of tables. A named constraint is `uq_<table>_<columns>`.
  - `from_entity(cls, entity)` and `to_entity(self)`, each only when the application calls it: no dead code to keep
    the pair. Repositories build rows with `from_entity` when the port takes an entity, never field by field; a port
    that takes an input schema (`users.create`) builds the row from it, with no `from_entity`.
  - A column filled from outside is bounded (`String(n)` for a text) by the constant its entry points check, the
    domain's for a word of the domain (`TRACK_NAME_MAX_LENGTH`): the check refuses cleanly, the column is the last
    guard against a value that would corrupt the data or fail a save. A `JSONB` column takes no bound: the entry check
    is its only guard, which a comment says where it is checked.
  - `JSONB` and `ARRAY(String)` from `sqlalchemy.dialects.postgresql`; `@declared_attr` for dynamic `__table_args__`.
- **Repositories** (canonical: `database/repositories/users.py`):
  - Take an `AsyncSession`; SQLAlchemy 2.0 `select/update/delete`; `.scalar_one_or_none()` / `.scalar_one()`.
  - **Never commit**: the unit of work commits. The session has `autoflush=False`: `flush()` after ORM changes
    (`session.add`, attribute changes) so constraints fail inside the method, then `refresh()` if needed. Statements
    run with `session.execute(insert/update/delete)` hit the database at once and need no flush.
  - `.returning()` instead of an extra SELECT; key returned rows by a column (e.g. fingerprint), never by position.
  - Upserts with `pg_insert(...).on_conflict_do_update(...)`.
  - A new repository is added to `UnitOfWorkPort` and `SQLUnitOfWork.__aenter__`.
