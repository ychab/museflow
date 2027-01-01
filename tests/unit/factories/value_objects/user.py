from polyfactory import Use
from polyfactory.factories.dataclass_factory import DataclassFactory

from museflow.domain.value_objects.user import ExternalIdentity


class ExternalIdentityFactory(DataclassFactory[ExternalIdentity]):
    __model__ = ExternalIdentity

    issuer = "https://accounts.google.com"
    email = Use(DataclassFactory.__faker__.email, domain="gmail.com")
    is_email_authoritative = True
