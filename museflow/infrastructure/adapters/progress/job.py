import logging
import uuid
from typing import assert_never

from museflow.application.outputs.progress import CandidatesFound
from museflow.application.outputs.progress import PicksMade
from museflow.application.outputs.progress import PlaylistCreated
from museflow.application.outputs.progress import ProgressEvent
from museflow.application.outputs.progress import StepAdvanced
from museflow.application.outputs.progress import StepDone
from museflow.application.outputs.progress import StepResumed
from museflow.application.outputs.progress import StepStarted
from museflow.application.outputs.progress import StrategyChosen
from museflow.application.ports.cache import JobProgressCachePort
from museflow.application.ports.progress import ProgressPort
from museflow.domain.exceptions import CacheUnavailableError
from museflow.domain.value_objects.job import JobProgress

logger = logging.getLogger(__name__)


class JobProgressAdapter(ProgressPort):
    """Keeps the step a job is at for the client that polls it.

    A step that ends stays until the next one starts: the client always has one to show.
    """

    def __init__(self, cache: JobProgressCachePort, job_id: uuid.UUID) -> None:
        self._cache = cache
        self._job_id = job_id

    async def publish(self, event: ProgressEvent) -> None:
        match event:
            case StepStarted():
                progress = JobProgress(
                    step=event.step,
                    attempt=event.attempt,
                    done=0 if event.total is not None else None,
                    total=event.total,
                )
            case StepAdvanced() | StepResumed():
                progress = JobProgress(step=event.step, done=event.done, total=event.total)
            case StepDone() | StrategyChosen() | CandidatesFound() | PicksMade() | PlaylistCreated():
                return
            case _:
                # An event added to the union without a case here: mypy fails
                assert_never(event)

        # Accepted risk: a Redis that hangs, rather than refuses, slows the job by its socket timeout at each event
        try:
            await self._cache.set(self._job_id, progress)
        except CacheUnavailableError as e:
            logger.warning(f"Job {self._job_id}: step {progress.step} not shown to its client: {e}")
