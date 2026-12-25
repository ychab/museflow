import dataclasses
import uuid
from datetime import UTC
from datetime import datetime
from typing import Any

from fastapi import status
from httpx import AsyncClient

import pytest

from museflow.application.inputs.taste import BuildTasteProfileJobInput
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.use_cases.track_history_import import ImportStreamingHistoryReport
from museflow.domain.entities.user import User
from museflow.domain.enums import JobErrorCode
from museflow.domain.enums import JobKind
from museflow.domain.enums import JobStatus
from museflow.domain.enums import ProgressStep
from museflow.domain.value_objects.job import JobProgress
from museflow.infrastructure.entrypoints.api.main import app
from museflow.infrastructure.settings.app import app_settings

from tests.integration.factories.models.job import JobModelFactory


class TestJobList:
    async def test__not_authenticated(self, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("job_list"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test__nominal(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        report = ImportStreamingHistoryReport(items_read=6, plays_total=4, plays_created=4, tracks_created=4)
        job_db = await JobModelFactory.create_async(
            user_id=user.id,
            status=JobStatus.DONE,
            input={"prefix": "history/1", "provider": "spotify", "min_ms_played": 30_000, "purge": False},
            result=dataclasses.asdict(report),
        )
        await JobModelFactory.create_async()

        response = await async_client.get(app.url_path_for("job_list"))

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        assert response_data["total"] == 1
        assert response_data["items"] == [
            {
                "id": str(job_db.id),
                "kind": job_db.kind.value,
                "status": "done",
                # Where its files are stays internal
                "input": {"provider": "spotify", "min_ms_played": 30_000, "purge": False},
                "result": dataclasses.asdict(report),
                "error": None,
                "progress": None,
                "created_at": job_db.created_at.isoformat().replace("+00:00", "Z"),
                "started_at": None,
                "finished_at": None,
            }
        ]

    async def test__running__progress(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        job_progress_cache: JobProgressCachePort,
    ) -> None:
        running_job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        # Ended: what is left of its progress is not shown
        failed_job_db = await JobModelFactory.create_async(
            user_id=user.id, status=JobStatus.FAILED, error_code=JobErrorCode.STALLED
        )
        progress = JobProgress(step=ProgressStep.HISTORY_SAVE, done=200, total=400)
        await job_progress_cache.set(running_job_db.id, progress)
        await job_progress_cache.set(failed_job_db.id, progress)

        response = await async_client.get(app.url_path_for("job_list"))

        assert response.status_code == status.HTTP_200_OK
        assert {item["id"]: item["progress"] for item in response.json()["items"]} == {
            str(running_job_db.id): {"step": "history_save", "attempt": None, "done": 200, "total": 400},
            str(failed_job_db.id): None,
        }


class TestJobGet:
    @pytest.mark.parametrize("job_status", [JobStatus.PENDING, JobStatus.RUNNING])
    async def test__nominal(
        self,
        job_status: JobStatus,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=job_status)

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["status"] == job_status.value
        # Not ended: the client polls again at the API's pace
        assert response.headers["Retry-After"] == str(app_settings.JOB_POLL_INTERVAL_SECONDS)

    @pytest.mark.parametrize(
        "job_params",
        [
            {
                "status": JobStatus.DONE,
                "result": dataclasses.asdict(
                    ImportStreamingHistoryReport(items_read=6, plays_total=4, plays_created=4, tracks_created=4)
                ),
            },
            {"status": JobStatus.FAILED, "error_code": JobErrorCode.PROVIDER_NOT_CONNECTED},
        ],
        ids=["done", "failed"],
    )
    async def test__ended__no_retry_after(
        self,
        job_params: dict[str, Any],
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, **job_params)

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["status"] == job_params["status"].value
        # Nothing left to poll
        assert "Retry-After" not in response.headers

    async def test__running__progress(
        self,
        user: User,
        access_token: str,
        async_client: AsyncClient,
        job_progress_cache: JobProgressCachePort,
    ) -> None:
        job_db = await JobModelFactory.create_async(user_id=user.id, status=JobStatus.RUNNING)
        await job_progress_cache.set(job_db.id, JobProgress(step=ProgressStep.DISCOVERY_PICKS, attempt=2))

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["progress"] == {
            "step": "discovery_picks",
            "attempt": 2,
            "done": None,
            "total": None,
        }

    async def test__failed__error(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        job_db = await JobModelFactory.create_async(
            user_id=user.id,
            status=JobStatus.FAILED,
            error_code=JobErrorCode.LLM_BUDGET_EXCEEDED,
            error_retry_at=datetime(2026, 1, 2, tzinfo=UTC),
        )

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["error"] == {
            "code": "llm_budget_exceeded",
            "retry_at": "2026-01-02T00:00:00Z",
            "message": (
                "The LLM budget of the period is spent: post the job again from retry_at, a taste build resumes "
                "where it stopped"
            ),
        }

    async def test__taste_build__typed(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        job_db = await JobModelFactory.create_async(
            user_id=user.id,
            kind=JobKind.TASTE_BUILD,
            status=JobStatus.DONE,
            input=BuildTasteProfileJobInput(title="Winter").model_dump(mode="json"),
            result={"name": "winter", "tracks_count": 120},
        )

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_200_OK
        response_data = response.json()
        assert response_data["kind"] == "taste_build"
        assert response_data["input"] == {"name": "winter", "title": "Winter", "rated_only": False}
        assert response_data["result"] == {"name": "winter", "tracks_count": 120}

    async def test__other_user__not_found(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        job_db = await JobModelFactory.create_async()

        response = await async_client.get(app.url_path_for("job_get", job_id=str(job_db.id)))

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"] == "Job not found"

    async def test__unknown__not_found(self, user: User, access_token: str, async_client: AsyncClient) -> None:
        response = await async_client.get(app.url_path_for("job_get", job_id=str(uuid.uuid4())))

        assert response.status_code == status.HTTP_404_NOT_FOUND
