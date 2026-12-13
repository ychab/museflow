import asyncio
import logging
import math
import uuid
from datetime import UTC
from datetime import datetime
from typing import cast

from museflow.application.inputs.taste import BuildTasteProfileConfigInput
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepResumed
from museflow.application.outputs.progress import StepStarted
from museflow.application.ports.profilers.taste import TasteProfilerPort
from museflow.application.ports.progress import ProgressPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.application.services.llm_budget import LLMBudgetService
from museflow.application.services.llm_usage import LLMUsageService
from museflow.domain.const import TASTE_PERIOD_TRACKS_MAX
from museflow.domain.const import TASTE_PERIOD_TRACKS_MIN
from museflow.domain.const import TASTE_PERIODS_MAX
from museflow.domain.entities.taste import TasteProfile
from museflow.domain.entities.user import User
from museflow.domain.enums import LLMOperation
from museflow.domain.enums import ProgressStep
from museflow.domain.enums import TasteProfileStatus
from museflow.domain.exceptions import TasteProfileBuildError
from museflow.domain.exceptions import TasteProfileBuildInProgressError
from museflow.domain.exceptions import TasteProfileBuildPausedError
from museflow.domain.exceptions import TasteProfileNoSeedError
from museflow.domain.exceptions import TasteProfileRatedOnlyMismatchError
from museflow.domain.exceptions import TasteProfilerRateLimitExceededError
from museflow.domain.value_objects.taste import ListeningPeriod
from museflow.domain.value_objects.taste import TasteProfileData

logger = logging.getLogger(__name__)


class BuildTasteProfileUseCase:
    def __init__(
        self,
        uow: UnitOfWorkPort,
        profiler: TasteProfilerPort,
        progress: ProgressPort,
    ) -> None:
        self._uow = uow
        self._profiler = profiler
        self._progress = progress
        self._llm_usage = LLMUsageService(uow=uow)
        self._llm_budget = LLMBudgetService(uow=uow)

    async def build_profile(self, user: User, config: BuildTasteProfileConfigInput) -> TasteProfile:
        """Builds the profile, or resumes it from its last checkpoint.

        A resumed build of a finished profile returns it as it is: nothing is left to build, and its checkpoint is
        gone, so a build would pay for it all again.

        Raises:
            TasteProfileBuildInProgressError: If another build of the profile is running, before any LLM call, or if
                another build took the profile over from this one, whose lease had expired.
            TasteProfileRatedOnlyMismatchError: If the build resumed had another `rated_only`, before any LLM call.
            TasteProfileBuildPausedError: If the profiler failed (rate limit, invalid reply): resume it at once.
            LLMBudgetExceededError: If the user's spend of a period reached its budget, before a period or the
                reflection: paused as well, the build resumes from its checkpoint once the period is over.
        """
        if config.resume:
            async with self._uow as uow:
                taste_profile = await uow.taste_profiles.get(user_id=user.id, name=config.name)

            if taste_profile is not None and taste_profile.status == TasteProfileStatus.FINISHED:
                logger.debug(f"Taste profile '{config.name}' already finished, nothing to resume")
                return taste_profile

            if taste_profile is not None and taste_profile.rated_only != config.rated_only:
                raise TasteProfileRatedOnlyMismatchError(
                    f"Taste profile '{config.name}' was started with rated_only={taste_profile.rated_only}: resume it "
                    f"with the same, or delete it to start again"
                )

        # Before any paid call: two builds of one profile would pay twice and overwrite each other's checkpoints.
        build_id = uuid.uuid4()

        async with self._uow as uow:
            claimed = await uow.taste_builds.claim(
                user_id=user.id,
                name=config.name,
                build_id=build_id,
                job_id=config.job_id,
                lease_duration=config.lease_duration,
            )

        if not claimed:
            raise TasteProfileBuildInProgressError(
                f"Another build of taste profile '{config.name}' is running: wait for it to end, or for its lease to "
                f"expire if it was killed (at most {config.lease_duration})"
            )

        # What the profiler spent since the last checkpoint is saved whatever the outcome: a paused build was billed
        # too. The build is the run its usage is saved under.
        try:
            profile = await self._build_profile(user, config, build_id)
        finally:
            if usages := self._profiler.pop_usages():
                await self._llm_usage.save(
                    user_id=user.id,
                    run_id=build_id,
                    operation=LLMOperation.TASTE_BUILD,
                    usages=usages,
                    profile_name=config.name,
                )

            await self._release_lease(user, config, build_id)

        return profile

    async def _build_profile(
        self,
        user: User,
        config: BuildTasteProfileConfigInput,
        build_id: uuid.UUID,
    ) -> TasteProfile:
        checkpoint = None
        if config.resume:
            async with self._uow as uow:
                checkpoint = await uow.taste_profiles.get_checkpoint(user.id, config.name)

        # A resume reads back the periods its first try cut, whatever was imported, rated or deleted since: cut again,
        # they would no longer follow those of the checkpoint, and the profile would mix both cuts.
        if checkpoint is not None:
            periods = checkpoint.periods
            current_profile: TasteProfileData | None = checkpoint.profile
            start_batch_index = checkpoint.batch_index
            logger.debug(f"Resuming taste profile from period {start_batch_index + 1} / {len(periods)}")
        else:
            periods = await self._get_periods(user, config)
            current_profile = None
            start_batch_index = 0

        # A track replayed in several periods seeds each, but counts once
        tracks_count = len({track.user_track.id for period in periods for track in period.tracks})

        plays_covered = round(
            sum(period.seeded_plays for period in periods) / sum(period.plays for period in periods), 3
        )

        logger.info(
            f"Taste profile '{config.name}' seeded with {tracks_count} tracks in {len(periods)} periods, "
            f"{plays_covered:.1%} of the plays",
            extra={"tracks_count": tracks_count, "periods": len(periods), "plays_covered": plays_covered},
        )

        profiler_metadata = {
            **self._profiler.profiler_metadata,
            "seeds": {"periods": len(periods), "plays_covered": plays_covered},
        }

        await self._progress.publish(StepStarted(step=ProgressStep.TASTE_PERIODS, total=len(periods)))

        if start_batch_index:
            await self._progress.publish(
                StepResumed(step=ProgressStep.TASTE_PERIODS, done=start_batch_index, total=len(periods))
            )

        # Index of the step in progress; len(periods) denotes the final reflection step.
        step = start_batch_index + 1
        try:
            for i, period in enumerate(periods, start=1):
                if i <= start_batch_index:
                    continue

                step = i
                await self._check_budget(user, config)

                logger.debug(
                    f"Processing taste profile period {i} / {len(periods)} "
                    f"({period.start.date()} to {period.end.date()}, {len(period.tracks)} tracks)"
                )

                segment = await self._profiler.build_profile_segment(period, user.locale)
                # Weighted by plays, the core identity is the mean over the listening so far, whatever the period size
                plays_processed = sum(done.plays for done in periods[:i])
                current_profile = (
                    segment
                    if current_profile is None
                    else await self._profiler.merge_profiles(
                        current_profile, segment, period.plays / plays_processed, user.locale
                    )
                )

                # One block per batch: a paid batch survives a later failure, and commits with its cost. Accepted risk:
                # the block rolled back (the lease taken over, the database unreachable) loses the cost of the period;
                # one period at most.
                usages = self._profiler.pop_usages()

                async with self._uow as uow:
                    await self._renew_lease(uow, user, config, build_id)
                    await uow.taste_profiles.upsert_checkpoint(
                        user_id=user.id,
                        name=config.name,
                        title=config.title,
                        logic_version=self._profiler.logic_version,
                        profiler_metadata=profiler_metadata,
                        tracks_count=tracks_count,
                        rated_only=config.rated_only,
                        profile_data=current_profile,
                        batch_index=i,
                        # Once, with the first period: they never change, and weigh megabytes. Accepted risk: about
                        # 26 MB at the two bounds of the periods, written once a build.
                        periods=periods if i == 1 else None,
                    )
                    await self._llm_usage.add_all(
                        user.id, build_id, LLMOperation.TASTE_BUILD, usages, profile_name=config.name, uow=uow
                    )

                await self._progress.publish(StepAdvanced(step=ProgressStep.TASTE_PERIODS, done=i, total=len(periods)))

                if config.throttling_sleep_seconds > 0 and i < len(periods):
                    logger.debug(f"Throttling: sleeping {config.throttling_sleep_seconds}s before next batch")
                    await asyncio.sleep(config.throttling_sleep_seconds)

            await self._progress.publish(StepDone(step=ProgressStep.TASTE_PERIODS))

            # The merged profile is already checkpointed: a reflection failure is resumable too.
            step = len(periods)
            await self._check_budget(user, config)

            logger.debug("Processing psychographic reflection")
            await self._progress.publish(StepStarted(step=ProgressStep.TASTE_REFLECT))

            current_profile = await self._profiler.reflect_on_profile(
                cast(TasteProfileData, current_profile), user.locale
            )

            await self._progress.publish(StepDone(step=ProgressStep.TASTE_REFLECT))
        except (TasteProfilerRateLimitExceededError, TasteProfileBuildError) as e:
            # The caller reports the pause from the exception: a warning here would print it twice
            logger.debug(
                f"Taste profile build failed at step {step} / {len(periods)}, pausing build: {e}",
                extra={"step": step, "total": len(periods)},
            )
            raise TasteProfileBuildPausedError(step, len(periods), reason=str(e)) from e

        taste_profile = TasteProfile(
            user_id=user.id,
            name=config.name,
            title=config.title,
            profile=current_profile,
            profiler_metadata=profiler_metadata,
            tracks_count=tracks_count,
            logic_version=self._profiler.logic_version,
            rated_only=config.rated_only,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        ).sort_timeline()

        # The reflection's cost commits with the profile, as a period's with its checkpoint.
        usages = self._profiler.pop_usages()

        async with self._uow as uow:
            await self._renew_lease(uow, user, config, build_id)
            taste_profile = await uow.taste_profiles.upsert(taste_profile)
            await self._llm_usage.add_all(
                user.id, build_id, LLMOperation.TASTE_BUILD, usages, profile_name=config.name, uow=uow
            )

        return taste_profile

    async def _check_budget(self, user: User, config: BuildTasteProfileConfigInput) -> None:
        # Before each period and the reflection, the first included: a job queued under the budget may start once
        # another one spent it. Not wrapped in TasteProfileBuildPausedError, which says the build may resume at once.
        # Accepted risk: the step that crosses the budget is paid, so the spend may end one step over it.
        if config.default_budgets is None:
            return

        async with self._uow:
            await self._llm_budget.check(user.id, config.default_budgets, now=datetime.now(UTC))

    async def _get_periods(self, user: User, config: BuildTasteProfileConfigInput) -> list[ListeningPeriod]:
        # Cut the listening history into periods holding the same number of plays, each seeded with the tracks played
        # in it, its most played past the bound: a period is described by what was listened to then, a track replayed
        # years later in each.
        min_score = 0 if config.rated_only else None

        async with self._uow as uow:
            played_tracks = await uow.track_plays.count_played_tracks(user_id=user.id, min_score=min_score)
            if not played_tracks:
                raise TasteProfileNoSeedError(f"No played tracks found for user {user.id}")

            periods = await uow.track_plays.get_periods(
                user_id=user.id,
                periods=min(TASTE_PERIODS_MAX, math.ceil(played_tracks / TASTE_PERIOD_TRACKS_MIN)),
                tracks_per_period=TASTE_PERIOD_TRACKS_MAX,
                min_score=min_score,
            )

        return periods

    async def _renew_lease(
        self,
        uow: UnitOfWorkPort,
        user: User,
        config: BuildTasteProfileConfigInput,
        build_id: uuid.UUID,
    ) -> None:
        """Checks the fencing token in the block of a write, before it: a build whose lease was taken over stops."""
        renewed = await uow.taste_builds.renew(
            user_id=user.id,
            name=config.name,
            build_id=build_id,
            lease_duration=config.lease_duration,
        )
        if not renewed:
            raise TasteProfileBuildInProgressError(
                f"Another build took taste profile '{config.name}' over, its lease having expired: this one stopped"
            )

    async def _release_lease(self, user: User, config: BuildTasteProfileConfigInput, build_id: uuid.UUID) -> None:
        # A failure must not hide the outcome of the build: the lease then expires on its own.
        try:
            async with self._uow as uow:
                await uow.taste_builds.release(user_id=user.id, name=config.name, build_id=build_id)
        except Exception:
            logger.warning(
                f"Failed to release the lease of taste profile '{config.name}', it expires on its own",
                exc_info=True,
                extra={"user_id": str(user.id)},
            )
