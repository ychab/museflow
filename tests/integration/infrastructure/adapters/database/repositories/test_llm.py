import uuid
from dataclasses import replace
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from museflow.application.outputs.llm import LLMUsageGroup
from museflow.application.outputs.llm import LLMUsageSummary
from museflow.application.outputs.llm import LLMUsageTotals
from museflow.application.ports.repositories.llm import LLMBudgetRepository
from museflow.application.ports.repositories.llm import LLMUsageRepository
from museflow.domain.entities.llm import LLMBudget
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMBudgetPeriod
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import LLMUsageGroupBy
from museflow.domain.enums import ReasoningEffort
from museflow.infrastructure.adapters.database.models.llm import LLMBudgetModel
from museflow.infrastructure.adapters.database.models.llm import LLMUsageModel
from museflow.infrastructure.adapters.database.models.playlist import PlaylistModel
from museflow.infrastructure.adapters.database.models.taste import TasteProfileModel

from tests.integration.factories.models.llm import LLMBudgetModelFactory
from tests.integration.factories.models.llm import LLMUsageModelFactory
from tests.integration.factories.models.playlist import PlaylistModelFactory
from tests.integration.factories.models.taste import TasteProfileModelFactory
from tests.integration.factories.models.user import UserModelFactory
from tests.unit.factories.entities.llm import LLMUsageRecordFactory


class TestLLMUsageSQLRepository:
    async def test__bulk_create__nominal(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        # A record keeps its date: an imported row is dated by its run, not by the import.
        records = [
            LLMUsageRecordFactory.build(user_id=user.id, created_at=datetime(2026, 1, 15, 10, 30, tzinfo=UTC)),
            LLMUsageRecordFactory.build(user_id=user.id),
        ]

        created = await llm_usage_repository.bulk_create(records)

        assert created == 2
        rows = (
            await async_session_db.execute(select(LLMUsageModel).where(LLMUsageModel.user_id == user.id))
        ).scalars()
        saved = sorted((row.to_entity() for row in rows), key=lambda record: record.id)
        assert saved == sorted(records, key=lambda record: record.id)

    async def test__bulk_create__already_there__skipped(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        record = LLMUsageRecordFactory.build(user_id=user.id)
        await llm_usage_repository.bulk_create([record])
        # Same user, run, step and model: another row of the same usage, as a second import of one file builds it.
        record_again = replace(record, id=uuid.uuid4(), usage=replace(record.usage, cost=record.usage.cost + 1))

        created = await llm_usage_repository.bulk_create([record_again, record_again])

        assert created == 0
        assert await llm_usage_repository.get_list(user_id=user.id) == [record]

    async def test__bulk_create__other_user__created(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        other_user_db = await UserModelFactory.create_async()
        record = LLMUsageRecordFactory.build(user_id=user.id)
        await llm_usage_repository.bulk_create([record])
        # The key is per user: another user's import of the same run is not a duplicate.
        record_other = replace(record, id=uuid.uuid4(), user_id=other_user_db.id)

        created = await llm_usage_repository.bulk_create([record_other])

        assert created == 1
        assert await llm_usage_repository.get_list(user_id=other_user_db.id) == [record_other]

    async def test__bulk_create__service__already_there__skipped(
        self,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        record = LLMUsageRecordFactory.build(user_id=None)
        await llm_usage_repository.bulk_create([record])

        created = await llm_usage_repository.bulk_create([replace(record, id=uuid.uuid4())])

        assert created == 0
        assert await llm_usage_repository.get_list(user_id=None) == [record]

    async def test__bulk_accumulate__same_run__summed(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id)
        run_id = uuid.uuid4()
        # A build paused before its first checkpoint knows no profile: a later batch links it, and none unlinks it.
        unlinked, linked = (
            LLMUsageRecordFactory.build(user_id=user.id, run_id=run_id, profile_id=profile_id, playlist_id=None)
            for profile_id in (None, profile_db.id)
        )
        await llm_usage_repository.bulk_accumulate([unlinked, linked])
        unlinked_again = replace(unlinked, id=uuid.uuid4(), profile_id=profile_db.id, created_at=datetime.now(UTC))
        linked_again = replace(linked, id=uuid.uuid4(), profile_id=None, created_at=datetime.now(UTC))

        await llm_usage_repository.bulk_accumulate([unlinked_again, linked_again])

        rows = (
            await async_session_db.execute(select(LLMUsageModel).where(LLMUsageModel.user_id == user.id))
        ).scalars()
        saved = {row.id: row.to_entity() for row in rows}
        assert set(saved) == {unlinked.id, linked.id}
        for record in (unlinked, linked):
            usage = record.usage
            assert saved[record.id] == replace(
                record,
                profile_id=profile_db.id,
                usage=replace(
                    usage,
                    calls=2 * usage.calls,
                    prompt_tokens=2 * usage.prompt_tokens,
                    completion_tokens=2 * usage.completion_tokens,
                    reasoning_tokens=2 * usage.reasoning_tokens,
                    cost=2 * usage.cost,
                    duration=2 * usage.duration,
                ),
            ), f"Record {record.id} not summed"

    async def test__bulk_accumulate__service__same_run__summed(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        record = LLMUsageRecordFactory.build(user_id=None)
        # Same run, step and model, but paid by a user: never added to the service's row.
        record_user = replace(record, id=uuid.uuid4(), user_id=user.id)
        await llm_usage_repository.bulk_accumulate([record, record_user])

        await llm_usage_repository.bulk_accumulate([replace(record, id=uuid.uuid4())])

        [saved] = await llm_usage_repository.get_list(user_id=None)
        assert (saved.id, saved.usage.calls, saved.usage.cost) == (
            record.id,
            2 * record.usage.calls,
            2 * record.usage.cost,
        )
        assert await llm_usage_repository.get_list(user_id=user.id) == [record_user]

    async def test__link_playlist__run_only(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)
        run_id = uuid.uuid4()
        run_dbs = await LLMUsageModelFactory.create_batch_async(size=2, user_id=user.id, run_id=run_id)
        other_run_db = await LLMUsageModelFactory.create_async(user_id=user.id)
        other_user_db = await LLMUsageModelFactory.create_async(run_id=run_id)

        await llm_usage_repository.link_playlist(user_id=user.id, run_id=run_id, playlist_id=playlist_db.id)

        rows = (await async_session_db.execute(select(LLMUsageModel.id, LLMUsageModel.playlist_id))).all()
        assert dict(rows) == {
            **{run_db.id: playlist_db.id for run_db in run_dbs},
            other_run_db.id: None,
            other_user_db.id: None,
        }

    async def test__get_list__nominal(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        other_user_db = await UserModelFactory.create_async()
        newer = LLMUsageRecordFactory.build(user_id=user.id, created_at=datetime(2026, 2, 1, tzinfo=UTC))
        older = LLMUsageRecordFactory.build(user_id=user.id, created_at=datetime(2026, 1, 1, tzinfo=UTC))
        foreign = LLMUsageRecordFactory.build(user_id=other_user_db.id)
        await llm_usage_repository.bulk_create([newer, older, foreign])

        records = await llm_usage_repository.get_list(user_id=user.id)

        assert records == [older, newer]

    async def test__profile_deleted__history_kept(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id)
        record = LLMUsageRecordFactory.build(user_id=user.id, profile_id=profile_db.id)
        await llm_usage_repository.bulk_create([record])

        await async_session_db.execute(delete(TasteProfileModel).where(TasteProfileModel.id == profile_db.id))

        profile_id = (
            await async_session_db.execute(select(LLMUsageModel.profile_id).where(LLMUsageModel.id == record.id))
        ).scalar_one()
        assert profile_id is None

    async def test__playlist_deleted__history_kept(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        playlist_db = await PlaylistModelFactory.create_async(user_id=user.id)
        record = LLMUsageRecordFactory.build(user_id=user.id, playlist_id=playlist_db.id)
        await llm_usage_repository.bulk_create([record])

        await async_session_db.execute(delete(PlaylistModel).where(PlaylistModel.id == playlist_db.id))

        playlist_id = (
            await async_session_db.execute(select(LLMUsageModel.playlist_id).where(LLMUsageModel.id == record.id))
        ).scalar_one()
        assert playlist_id is None

    async def test__sum_cost__since(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        other_user_db = await UserModelFactory.create_async()
        since = datetime(2026, 11, 30, tzinfo=UTC)
        await LLMUsageModelFactory.create_async(user_id=user.id, created_at=since, cost=Decimal("0.25"))
        await LLMUsageModelFactory.create_async(user_id=user.id, created_at=since + timedelta(days=2), cost=Decimal(1))
        await LLMUsageModelFactory.create_async(
            user_id=user.id, created_at=since - timedelta(seconds=1), cost=Decimal(5)
        )
        await LLMUsageModelFactory.create_async(user_id=other_user_db.id, created_at=since, cost=Decimal(7))

        cost = await llm_usage_repository.sum_cost(user.id, since=since)

        assert cost == Decimal("1.25")

    async def test__sum_cost__service(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        since = datetime(2026, 11, 30, tzinfo=UTC)
        await LLMUsageModelFactory.create_async(user_id=None, created_at=since, cost=Decimal("0.25"))
        await LLMUsageModelFactory.create_async(user_id=user.id, created_at=since, cost=Decimal(7))

        assert await llm_usage_repository.sum_cost(None, since=since) == Decimal("0.25")
        assert await llm_usage_repository.sum_cost(user.id, since=since) == Decimal(7)

    async def test__sum_cost__none(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        cost = await llm_usage_repository.sum_cost(user.id, since=datetime(2026, 11, 30, tzinfo=UTC))

        assert cost == Decimal(0)

    async def test__summarize__empty(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.OPERATION])
        assert summary == LLMUsageSummary(groups=[], total=LLMUsageTotals())

    async def test__summarize__by_operation(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        await LLMUsageModelFactory.create_async(
            user_id=user.id,
            operation=LLMOperation.ENRICH,
            calls=1,
            prompt_tokens=100,
            completion_tokens=50,
            reasoning_tokens=10,
            cost=Decimal("0.010000"),
            duration=timedelta(seconds=2),
        )

        for cost in ("0.020000", "0.030000"):
            await LLMUsageModelFactory.create_async(
                user_id=user.id,
                operation=LLMOperation.DISCOVER,
                calls=3,
                prompt_tokens=1000,
                completion_tokens=500,
                reasoning_tokens=200,
                cost=Decimal(cost),
                duration=timedelta(seconds=3),
            )

        # Another user's spending stays out.
        await LLMUsageModelFactory.create_async(operation=LLMOperation.DISCOVER)

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.OPERATION])

        assert summary == LLMUsageSummary(
            groups=[
                LLMUsageGroup(
                    values=["discover"],
                    totals=LLMUsageTotals(
                        runs=2,
                        calls=6,
                        prompt_tokens=2000,
                        completion_tokens=1000,
                        reasoning_tokens=400,
                        cost=Decimal("0.050000"),
                        duration=timedelta(seconds=6),
                    ),
                ),
                LLMUsageGroup(
                    values=["enrich"],
                    totals=LLMUsageTotals(
                        runs=1,
                        calls=1,
                        prompt_tokens=100,
                        completion_tokens=50,
                        reasoning_tokens=10,
                        cost=Decimal("0.010000"),
                        duration=timedelta(seconds=2),
                    ),
                ),
            ],
            total=LLMUsageTotals(
                runs=3,
                calls=7,
                prompt_tokens=2100,
                completion_tokens=1050,
                reasoning_tokens=410,
                cost=Decimal("0.060000"),
                duration=timedelta(seconds=8),
            ),
        )

    async def test__summarize__by_step__run_counted_once_in_total(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        run_id = uuid.uuid4()
        await LLMUsageModelFactory.create_async(
            user_id=user.id, run_id=run_id, step="profiler segment", cost=Decimal("0.300000")
        )
        await LLMUsageModelFactory.create_async(
            user_id=user.id, run_id=run_id, step="profiler merge", cost=Decimal("0.100000")
        )

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.STEP])

        assert [(group.values, group.totals.runs, group.totals.cost) for group in summary.groups] == [
            (["profiler segment"], 1, Decimal("0.300000")),
            (["profiler merge"], 1, Decimal("0.100000")),
        ]
        assert summary.total.runs == 1
        assert summary.total.cost == Decimal("0.400000")

    async def test__summarize__by_model(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        await LLMUsageModelFactory.create_async(user_id=user.id, model="google/gemini-3.5-flash", cost=Decimal(1))
        await LLMUsageModelFactory.create_async(user_id=user.id, model="openai/gpt-5-mini", cost=Decimal(2))

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.MODEL])

        assert [group.values for group in summary.groups] == [["openai/gpt-5-mini"], ["google/gemini-3.5-flash"]]

    async def test__summarize__by_effort(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        for effort, cost in ((ReasoningEffort.MEDIUM, 1), (ReasoningEffort.LOW, 3), (ReasoningEffort.LOW, 1)):
            await LLMUsageModelFactory.create_async(user_id=user.id, reasoning_effort=effort, cost=Decimal(cost))

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.EFFORT])

        assert [(group.values, group.totals.runs, group.totals.cost) for group in summary.groups] == [
            (["low"], 2, Decimal("4.000000")),
            (["medium"], 1, Decimal("1.000000")),
        ]

    async def test__summarize__by_model__by_effort(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        # The flash model costs 5 in all, so it comes first, even though the pro model has the priciest effort (4).
        for model, effort, cost in (
            ("google/gemini-3.1-pro-preview", ReasoningEffort.HIGH, 4),
            ("google/gemini-3.8-flash", ReasoningEffort.MEDIUM, 1),
            ("google/gemini-3.8-flash", ReasoningEffort.LOW, 3),
            ("google/gemini-3.8-flash", ReasoningEffort.LOW, 1),
        ):
            await LLMUsageModelFactory.create_async(
                user_id=user.id, model=model, reasoning_effort=effort, cost=Decimal(cost)
            )

        summary = await llm_usage_repository.summarize(
            user_id=user.id, group_by=[LLMUsageGroupBy.MODEL, LLMUsageGroupBy.EFFORT]
        )

        assert [(group.values, group.totals.runs, group.totals.cost) for group in summary.groups] == [
            (["google/gemini-3.8-flash", "low"], 2, Decimal("4.000000")),
            (["google/gemini-3.8-flash", "medium"], 1, Decimal("1.000000")),
            (["google/gemini-3.1-pro-preview", "high"], 1, Decimal("4.000000")),
        ]
        assert summary.total.runs == 4
        assert summary.total.cost == Decimal(9)

    async def test__summarize__by_month__by_operation(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        # Months stay chronological whatever they cost; operations follow their cost within each month.
        for month, operation, cost in (
            (11, LLMOperation.ENRICH, 1),
            (11, LLMOperation.DISCOVER, 2),
            (11, LLMOperation.EXPLORE, 3),
            (10, LLMOperation.ENRICH, 5),
        ):
            await LLMUsageModelFactory.create_async(
                user_id=user.id,
                operation=operation,
                created_at=datetime(2026, month, 15, tzinfo=UTC),
                cost=Decimal(cost),
            )

        summary = await llm_usage_repository.summarize(
            user_id=user.id, group_by=[LLMUsageGroupBy.MONTH, LLMUsageGroupBy.OPERATION]
        )

        assert [group.values for group in summary.groups] == [
            ["2026-10", "enrich"],
            ["2026-11", "explore"],
            ["2026-11", "discover"],
            ["2026-11", "enrich"],
        ]

    async def test__summarize__by_month__chronological(
        self,
        user: User,
        llm_usage_repository: LLMUsageRepository,
    ) -> None:
        for month, cost in ((10, 1), (9, 3), (11, 2)):
            await LLMUsageModelFactory.create_async(
                user_id=user.id, created_at=datetime(2026, month, 15, tzinfo=UTC), cost=Decimal(cost)
            )

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.MONTH])

        assert [group.values for group in summary.groups] == [["2026-09"], ["2026-10"], ["2026-11"]]

    async def test__summarize__by_profile(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        profile_db = await TasteProfileModelFactory.create_async(user_id=user.id, name="evening")
        await LLMUsageModelFactory.create_async(user_id=user.id, profile_id=profile_db.id, cost=Decimal(2))
        await LLMUsageModelFactory.create_async(user_id=user.id, profile_id=None, cost=Decimal(1))

        summary = await llm_usage_repository.summarize(user_id=user.id, group_by=[LLMUsageGroupBy.PROFILE])

        assert [group.values for group in summary.groups] == [["evening"], [None]]

    async def test__summarize__since__until(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        # Both days are included, from the first minute of `since` to the last one of `until`.
        for created_at, cost in (
            (datetime(2026, 10, 31, 23, 59, tzinfo=UTC), 1),
            (datetime(2026, 11, 1, 0, 0, tzinfo=UTC), 2),
            (datetime(2026, 11, 2, 23, 59, tzinfo=UTC), 4),
            (datetime(2026, 11, 3, 0, 0, tzinfo=UTC), 8),
        ):
            await LLMUsageModelFactory.create_async(user_id=user.id, created_at=created_at, cost=Decimal(cost))

        summary = await llm_usage_repository.summarize(
            user_id=user.id, group_by=[LLMUsageGroupBy.MONTH], since=date(2026, 11, 1), until=date(2026, 11, 2)
        )

        assert [group.values for group in summary.groups] == [["2026-11"]]
        assert summary.total.runs == 2
        assert summary.total.cost == Decimal(6)

    async def test__summarize__operation(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        await LLMUsageModelFactory.create_async(user_id=user.id, operation=LLMOperation.ENRICH, cost=Decimal(1))
        await LLMUsageModelFactory.create_async(user_id=user.id, operation=LLMOperation.DISCOVER, cost=Decimal(2))

        summary = await llm_usage_repository.summarize(
            user_id=user.id, group_by=[LLMUsageGroupBy.OPERATION], operation=LLMOperation.ENRICH
        )

        assert [group.values for group in summary.groups] == [["enrich"]]
        assert summary.total.cost == Decimal(1)

    async def test__summarize__all_users__by_user(self, llm_usage_repository: LLMUsageRepository) -> None:
        alice_db = await UserModelFactory.create_async(email="alice@example.com")
        bob_db = await UserModelFactory.create_async(email="bob@example.com")
        await LLMUsageModelFactory.create_async(user_id=alice_db.id, cost=Decimal(1))
        await LLMUsageModelFactory.create_async(user_id=bob_db.id, cost=Decimal(2))
        await LLMUsageModelFactory.create_async(user_id=bob_db.id, cost=Decimal(3))
        # Paid by the service.
        await LLMUsageModelFactory.create_async(user_id=None, cost=Decimal(4))

        summary = await llm_usage_repository.summarize(user_id=None, group_by=[LLMUsageGroupBy.USER])

        assert [(group.values, group.totals.runs, group.totals.cost) for group in summary.groups] == [
            (["bob@example.com"], 2, Decimal(5)),
            ([None], 1, Decimal(4)),
            (["alice@example.com"], 1, Decimal(1)),
        ]
        assert summary.total.runs == 4
        assert summary.total.cost == Decimal(10)

    async def test__summarize__all_users__by_profile(self, llm_usage_repository: LLMUsageRepository) -> None:
        alice_db = await UserModelFactory.create_async(email="alice@example.com")
        bob_db = await UserModelFactory.create_async(email="bob@example.com")

        # Same profile name for both users: the email keeps them apart.
        for user_db, cost in ((alice_db, 3), (bob_db, 2)):
            profile_db = await TasteProfileModelFactory.create_async(user_id=user_db.id, name="evening")
            await LLMUsageModelFactory.create_async(user_id=user_db.id, profile_id=profile_db.id, cost=Decimal(cost))

        await LLMUsageModelFactory.create_async(user_id=bob_db.id, profile_id=None, cost=Decimal(1))

        summary = await llm_usage_repository.summarize(user_id=None, group_by=[LLMUsageGroupBy.PROFILE])

        assert [group.values for group in summary.groups] == [
            ["alice@example.com / evening"],
            ["bob@example.com / evening"],
            [None],
        ]

    async def test__summarize__by_run__by_step(self, user: User, llm_usage_repository: LLMUsageRepository) -> None:
        build_id = uuid.uuid4()

        # A build saves its rows together, one per step: they make one run, dated by its first row.
        for step, cost in (("profiler merge", 1), ("profiler segment", 2)):
            await LLMUsageModelFactory.create_async(
                user_id=user.id,
                run_id=build_id,
                step=step,
                created_at=datetime(2026, 11, 3, 10, 0, tzinfo=UTC),
                cost=Decimal(cost),
            )

        # Older, and pricier: runs stay chronological.
        await LLMUsageModelFactory.create_async(
            user_id=user.id, step="enricher", created_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC), cost=Decimal(5)
        )

        summary = await llm_usage_repository.summarize(
            user_id=user.id, group_by=[LLMUsageGroupBy.RUN, LLMUsageGroupBy.STEP]
        )

        assert [(group.values, group.totals.cost) for group in summary.groups] == [
            (["2026-11-02 09:30:00", "enricher"], Decimal(5)),
            (["2026-11-03 10:00:00", "profiler segment"], Decimal(2)),
            (["2026-11-03 10:00:00", "profiler merge"], Decimal(1)),
        ]
        assert summary.total.runs == 2


class TestLLMBudgetSQLRepository:
    async def test__get_list__nominal(self, user: User, llm_budget_repository: LLMBudgetRepository) -> None:
        other_user_db = await UserModelFactory.create_async()
        week_db = await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK)
        day_db = await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY)
        await LLMBudgetModelFactory.create_async(user_id=other_user_db.id, period=LLMBudgetPeriod.WEEK)

        budgets = await llm_budget_repository.get_list(user.id)

        assert budgets == [day_db.to_entity(), week_db.to_entity()]

    async def test__upsert__created(
        self,
        async_session_db: AsyncSession,
        user: User,
        llm_budget_repository: LLMBudgetRepository,
    ) -> None:
        budget = LLMBudget(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal("1.5"))

        saved = await llm_budget_repository.upsert(budget)

        assert saved == budget
        budget_db = (
            await async_session_db.execute(select(LLMBudgetModel).where(LLMBudgetModel.user_id == user.id))
        ).scalar_one()
        assert budget_db.amount == Decimal("1.5")

    async def test__upsert__same_period__amount_replaced(
        self,
        user: User,
        llm_budget_repository: LLMBudgetRepository,
    ) -> None:
        budget_db = await LLMBudgetModelFactory.create_async(
            user_id=user.id,
            period=LLMBudgetPeriod.WEEK,
            amount=Decimal(2),
        )

        saved = await llm_budget_repository.upsert(
            LLMBudget(user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(5))
        )

        assert saved == LLMBudget(id=budget_db.id, user_id=user.id, period=LLMBudgetPeriod.WEEK, amount=Decimal(5))
        assert await llm_budget_repository.get_list(user.id) == [saved]

    async def test__delete__nominal(self, user: User, llm_budget_repository: LLMBudgetRepository) -> None:
        await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.WEEK)
        day_db = await LLMBudgetModelFactory.create_async(user_id=user.id, period=LLMBudgetPeriod.DAY)

        deleted = await llm_budget_repository.delete(user.id, LLMBudgetPeriod.WEEK)

        assert deleted is True
        assert await llm_budget_repository.get_list(user.id) == [day_db.to_entity()]

    async def test__delete__none(self, user: User, llm_budget_repository: LLMBudgetRepository) -> None:
        deleted = await llm_budget_repository.delete(user.id, LLMBudgetPeriod.WEEK)

        assert deleted is False
