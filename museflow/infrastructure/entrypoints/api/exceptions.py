"""The errors the API raises itself, before or around a use case: each gets its `Problem` in `PROBLEMS`."""


# --- Authentication ---
class AccessTokenExpiredError(Exception): ...


class AccessTokenInvalidError(Exception): ...


class UserSessionEndedError(Exception): ...


class GoogleLoginNotConfiguredError(Exception): ...


# --- Push ---
class PushNotConfiguredError(Exception): ...


# --- Request ---
class RedirectUriNotAllowedError(Exception): ...


class TrackCursorInvalidError(Exception): ...


class RatingRangeInvalidError(Exception): ...


class TierNotApplicableError(Exception): ...


class ArtistFilterNotApplicableError(Exception): ...
