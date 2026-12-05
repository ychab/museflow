from museflow.application.ports.providers.oauth import ProviderOAuthPort
from museflow.application.ports.security import StateTokenGeneratorPort
from museflow.application.ports.unit_of_work import UnitOfWorkPort
from museflow.domain.entities.user import User
from museflow.domain.enums import MusicProvider


async def build_oauth_redirect_url(
    user: User,
    provider: MusicProvider,
    uow: UnitOfWorkPort,
    provider_oauth: ProviderOAuthPort,
    state_token_generator: StateTokenGeneratorPort,
) -> str:
    """Returns the URL of the provider's consent page, and saves the state its callback must bring back."""
    state = state_token_generator.generate()
    authorization_url = provider_oauth.get_authorization_url(state=state)

    async with uow:
        await uow.auth_states.upsert(user_id=user.id, provider=provider, state=state)

    return authorization_url
