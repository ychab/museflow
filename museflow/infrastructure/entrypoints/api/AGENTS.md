# API rules

Rules for the FastAPI entrypoint under `museflow/infrastructure/entrypoints/api/`, on top of the root `AGENTS.md` and
`entrypoints/AGENTS.md`. After any change of a route or an API schema, `make openapi` regenerates `openapi.json`.

- **API schemas** follow the route that answers with them, not how generic they look: under `vN/schemas/` when the
  route is versioned, part of that version's contract; in `api/schemas.py` when it is not (the error body
  `ProblemDetails` answered by every route, the paging parameters, the `/health` check). In `v1/schemas/`, one module
  per endpoint module, named alike (`v1/schemas/playlists.py` for `v1/endpoints/playlists.py`); `v1/schemas/common.py`
  holds what every theme of the version reuses (`PageResponse[T]`, `SuccessResponse`). A shape a later version reuses
  as is moves up to `api/schemas.py` then, not before. A request turned into an application input goes through a
  standalone mapper in `v1/mappers/`, one module per schema module (`v1/mappers/users.py`: `to_user_update_input_from_update`),
  never a method of the schema.
- **API errors** (`entrypoints/api/errors.py`): a route catches no domain exception. Each one it lets through gets a
  `Problem` (status, `ProblemCode`, fixed detail) in `PROBLEMS`, answered as an RFC 9457 problem details body. An error
  the API decides itself (an expired token, an invalid cursor) is an exception of `api/exceptions.py` in the same
  table, never an `HTTPException`, which only gets the generic code of its status: the client could not tell it
  apart. Another user's object is a 404, as an unknown one.
- **Paging:** a collection is paged with `PageParamsDep` and `PageResponse[T]`.
- **Uploads:** the router of a route that takes a file and needs a login is built with `route_class=TokenFirstRoute`
  (`api/routing.py`): FastAPI reads a form whole before it checks the token.
