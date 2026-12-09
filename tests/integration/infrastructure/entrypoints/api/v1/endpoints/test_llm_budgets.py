from datetime import UTC
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from fastapi import status
from httpx import AsyncClient

import pytest

from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.types import LLMBudgetAmounts
from museflow.domain.utils.llm import get_period_bounds
from museflow.infrastructure.entrypoints.api.dependencies import get_default_llm_budgets
from museflow.infrastructure.entrypoints.api.main import app

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.user import UserModelFactory


class TestLLMBudgetList:
    @pytest.fixture
    def url(self) -> str:
        return app.url_path_for("llm_budget_list")

    @pytest.fixture
    def default_llm_budgets(self, request: pytest.FixtureRequest) -> LLMBudgetAmounts:
        default_budgets: LLMBudgetAmounts = request.param
        app.dependency_overrides[get_default_llm_budgets] = lambda: default_budgets
        return default_budgets

    async def test__not_authenticated(self, url: str, async_client: AsyncClient) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("default_llm_budgets", [{LLMBudgetPeriod.WEEK: Decimal(2)}], indirect=True)
    async def test__nominal(
        self,
        url: str,
        default_llm_budgets: LLMBudgetAmounts,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        now = datetime.now(UTC)
        _, day_end = get_period_bounds(LLMBudgetPeriod.DAY, now)
        week_start, week_end = get_period_bounds(LLMBudgetPeriod.WEEK, now)
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY, amount=Decimal("0.5"))
        await LLMUsageModelFactory.create_async(user_id=user.id, cost=Decimal("0.6"), created_at=now)
        await LLMUsageModelFactory.create_async(
            user_id=user.id, cost=Decimal(1), created_at=week_start - timedelta(seconds=1)
        )
        other_user_db = await UserModelFactory.create_async()
        await LLMUsageModelFactory.create_async(user_id=other_user_db.id, cost=Decimal(1), created_at=now)

        response = await async_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "items": [
                # 0.6 spent of 0.5: capped at all of it
                {"period": "day", "used_share": 1.0, "resets_at": day_end.isoformat().replace("+00:00", "Z")},
                # The default budget of 2, last week's spend left out
                {"period": "week", "used_share": 0.3, "resets_at": week_end.isoformat().replace("+00:00", "Z")},
            ],
        }

    @pytest.mark.parametrize("default_llm_budgets", [{}], indirect=True)
    async def test__none_capped(
        self,
        url: str,
        default_llm_budgets: LLMBudgetAmounts,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        response = await async_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"items": []}

    @pytest.mark.parametrize("default_llm_budgets", [{LLMBudgetPeriod.WEEK: Decimal(2)}], indirect=True)
    async def test__zero_budget(
        self,
        url: str,
        default_llm_budgets: LLMBudgetAmounts,
        user: User,
        access_token: str,
        async_client: AsyncClient,
    ) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(0))

        response = await async_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert [(item["period"], item["used_share"]) for item in response.json()["items"]] == [("week", 1.0)]
