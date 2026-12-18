from collections.abc import Callable
from collections.abc import Coroutine
from typing import Any

from fastapi import Request
from fastapi import Response
from fastapi.routing import APIRoute

from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_claims
from museflow.infrastructure.entrypoints.api.dependencies import get_access_token_manager
from museflow.infrastructure.entrypoints.api.dependencies import get_wiring
from museflow.infrastructure.entrypoints.api.dependencies import oauth2_scheme


class TokenFirstRoute(APIRoute):
    """Checks the access token before the body is read: FastAPI reads a form whole before it solves the dependencies,
    so an anonymous client would otherwise make the API receive an upload of the largest size allowed.

    The signature and the expiry only, without the database: `get_current_user` still checks the session, after the
    body. Accepted risk: the body of a token whose session ended is read until the token expires.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def check_token_then_handle(request: Request) -> Response:
            # Called as plain functions, out of FastAPI's dependency injection: its overrides don't apply here
            token = await oauth2_scheme(request)
            # The scheme raises the 401 rather than return None
            get_access_token_claims(token, get_access_token_manager(get_wiring(request)))  # type: ignore[arg-type]
            return await handler(request)

        return check_token_then_handle
