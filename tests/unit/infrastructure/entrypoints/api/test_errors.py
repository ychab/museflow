import json
import logging
from collections import Counter

from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import status
from fastapi.testclient import TestClient

import pytest

from museflow.infrastructure.entrypoints.api.errors import PROBLEMS
from museflow.infrastructure.entrypoints.api.errors import Problem
from museflow.infrastructure.entrypoints.api.errors import ProblemDetailsHandler
from museflow.infrastructure.entrypoints.api.middlewares import RequestIdMiddleware
from museflow.infrastructure.entrypoints.api.schemas import ProblemCode
from museflow.infrastructure.observability.loggers.formatters import JsonFormatter


class _ParentError(Exception): ...


class _ChildError(_ParentError): ...


class TestProblemDetailsHandler:
    @pytest.fixture
    def client(self) -> TestClient:
        app = FastAPI()
        problem = Problem(status=status.HTTP_409_CONFLICT, code=ProblemCode.JOB_ALREADY_ACTIVE, detail="Parent")
        ProblemDetailsHandler({_ParentError: problem}).register(app)
        app.add_middleware(RequestIdMiddleware)

        @app.get("/child")
        async def child() -> None:
            raise _ChildError()

        @app.get("/teapot")
        async def teapot() -> None:
            raise HTTPException(status_code=status.HTTP_418_IM_A_TEAPOT)

        @app.get("/unexpected")
        async def unexpected() -> None:
            raise RuntimeError("secret internals")

        return TestClient(app, raise_server_exceptions=False)

    def test__domain_error__subclass(self, client: TestClient) -> None:
        response = client.get("/child")

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"] == "Parent"
        assert response.json()["code"] == "job_already_active"

    @pytest.mark.parametrize(
        ("method", "path", "status_code", "code"),
        [
            ("GET", "/unknown", status.HTTP_404_NOT_FOUND, "not_found"),
            ("POST", "/child", status.HTTP_405_METHOD_NOT_ALLOWED, "method_not_allowed"),
            ("GET", "/teapot", status.HTTP_418_IM_A_TEAPOT, "http_error"),
        ],
    )
    def test__http_error(self, client: TestClient, method: str, path: str, status_code: int, code: str) -> None:
        response = client.request(method, path)

        assert response.status_code == status_code
        assert response.json()["code"] == code

    def test__unexpected_error(self, client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
        caplog.handler.setFormatter(JsonFormatter())

        with caplog.at_level(logging.ERROR):
            response = client.get("/unexpected", headers={"X-Request-ID": "web-1a2b"})

        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json() == {
            "type": "about:blank",
            "title": "Internal Server Error",
            "status": 500,
            "detail": "An unexpected error occurred",
            "instance": "/unexpected",
            "code": "unexpected",
        }
        assert "secret internals" not in response.text
        assert response.headers["X-Request-ID"] == "web-1a2b"
        line = json.loads(caplog.text)
        assert line["message"] == "Unexpected error: GET /unexpected"
        assert line["request_id"] == "web-1a2b"


class TestProblems:
    def test__codes__distinct(self) -> None:
        counts = Counter(problem.code for problem in PROBLEMS.values())

        # One problem for a client each: an address an account already holds, and a session that ended, before the
        # check of the access token or just after
        assert {code: count for code, count in counts.items() if count > 1} == {
            ProblemCode.EMAIL_TAKEN: 2,
            ProblemCode.USER_SESSION_ENDED: 2,
        }

    def test__codes__all_answered(self) -> None:
        answered = {problem.code for problem in PROBLEMS.values()} | {
            ProblemCode.VALIDATION_ERROR,
            ProblemCode.REQUEST_MALFORMED,
            ProblemCode.NOT_AUTHENTICATED,
            ProblemCode.NOT_FOUND,
            ProblemCode.METHOD_NOT_ALLOWED,
            ProblemCode.HTTP_ERROR,
            ProblemCode.UNEXPECTED,
        }

        assert answered == set(ProblemCode)
