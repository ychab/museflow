from typing import Annotated

from fastapi import APIRouter
from fastapi import Path
from fastapi import Request
from fastapi import Response
from fastapi import status

from museflow.application.inputs.taste import BuildTasteProfileJobInput
from museflow.application.use_cases.taste_profile_build_queue import queue_taste_profile_build
from museflow.application.use_cases.taste_profile_default_set import set_taste_profile_default
from museflow.application.use_cases.taste_profile_delete import delete_taste_profile
from museflow.application.use_cases.taste_profile_get import get_taste_profile
from museflow.application.use_cases.taste_profile_list import get_taste_profiles
from museflow.domain.const import TASTE_PROFILE_NAME_PATTERN
from museflow.infrastructure.entrypoints.api.const import JOB_QUEUED_RESPONSE
from museflow.infrastructure.entrypoints.api.dependencies import CurrentUserDep
from museflow.infrastructure.entrypoints.api.dependencies import DefaultLLMBudgetsDep
from museflow.infrastructure.entrypoints.api.dependencies import PageParamsDep
from museflow.infrastructure.entrypoints.api.dependencies import UnitOfWorkDep
from museflow.infrastructure.entrypoints.api.errors import LLM_BUDGET_EXCEEDED_RESPONSE
from museflow.infrastructure.entrypoints.api.schemas import ProblemDetails
from museflow.infrastructure.entrypoints.api.v1.schemas.common import PageResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.jobs import TasteBuildJobResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.taste_profiles import TasteProfileResponse
from museflow.infrastructure.entrypoints.api.v1.schemas.taste_profiles import TasteProfileSummaryResponse
from museflow.infrastructure.entrypoints.api.v1.utils import set_job_retry_after

router = APIRouter()

TasteProfileNamePath = Annotated[str, Path(pattern=TASTE_PROFILE_NAME_PATTERN, description="The profile's name")]


@router.post(
    "",
    name="taste_profile_build",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_202_ACCEPTED: JOB_QUEUED_RESPONSE,
        status.HTTP_409_CONFLICT: {
            "model": ProblemDetails,
            "description": "The profile is already built, was started with another rated_only, has no played track to start from, or a build is already running",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: LLM_BUDGET_EXCEEDED_RESPONSE,
    },
)
async def build_taste_profile(
    *,
    job_in: BuildTasteProfileJobInput,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    default_budgets: DefaultLLMBudgetsDep,
    uow: UnitOfWorkDep,
) -> TasteBuildJobResponse:
    """Queues the build of a taste profile from the listening history, by an LLM: poll the job it answers until it is
    done or failed, then read the profile by its name.

    A profile still `building` (its job failed, e.g. paused on a rate limit) resumes from its last period saved: send
    the same request again. It reads back the periods of its first try, whatever was imported or rated since, so it
    takes the same `rated_only`. A profile already built must be deleted first.
    """
    job = await queue_taste_profile_build(user=current_user, job_in=job_in, default_budgets=default_budgets, uow=uow)

    response.headers["Location"] = request.app.url_path_for("job_get", job_id=str(job.id))
    set_job_retry_after(response, job)
    return TasteBuildJobResponse.model_validate(job)


@router.get("", name="taste_profile_list")
async def list_taste_profiles(
    *,
    page_params: PageParamsDep,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> PageResponse[TasteProfileSummaryResponse]:
    """The user's taste profiles, the last updated first, without their data."""
    page = await get_taste_profiles(
        user_id=current_user.id,
        uow=uow,
        limit=page_params.limit,
        offset=page_params.offset,
    )
    return PageResponse[TasteProfileSummaryResponse].model_validate(page)


@router.get(
    "/{name}",
    name="taste_profile_get",
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no profile of this name"}
    },
)
async def view_taste_profile(
    name: TasteProfileNamePath,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> TasteProfileResponse:
    """A taste profile with its data: partial while its status is `building`."""
    taste_profile = await get_taste_profile(user_id=current_user.id, name=name, uow=uow)
    return TasteProfileResponse.model_validate(taste_profile.with_latest_era_first())


@router.put(
    "/{name}/default",
    name="taste_profile_default_set",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no profile of this name"}
    },
)
async def choose_default_taste_profile(
    name: TasteProfileNamePath,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Makes a taste profile the default one, which guides a discovery playlist that names none.

    The first profile of a user is the default, and a new build never changes it. A profile still `building` is
    accepted: a discovery answers 409 until it is built.
    """
    await set_taste_profile_default(user_id=current_user.id, name=name, uow=uow)


@router.delete(
    "/{name}",
    name="taste_profile_delete",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ProblemDetails, "description": "The user has no profile of this name"},
        status.HTTP_409_CONFLICT: {"model": ProblemDetails, "description": "A build of the profile is running"},
    },
)
async def remove_taste_profile(
    name: TasteProfileNamePath,
    current_user: CurrentUserDep,
    uow: UnitOfWorkDep,
) -> None:
    """Deletes a taste profile; the playlists built from it are kept. Rebuilding it takes a full, paid build.

    The most recently created profile left takes over a default deleted.
    """
    await delete_taste_profile(user_id=current_user.id, name=name, uow=uow)
