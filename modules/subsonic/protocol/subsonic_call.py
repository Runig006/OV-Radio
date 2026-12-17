from dataclasses import dataclass
from urllib.parse import parse_qsl

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.user import User

from .subsonic_error import ERROR_GENERIC, ERROR_MISSING_PARAMETER, SubsonicError

FORMAT_JSON = "json"
FORMAT_XML = "xml"
RESPONSE_FORMATS: tuple[str, ...] = (FORMAT_JSON, FORMAT_XML)
DEFAULT_RESPONSE_FORMAT = FORMAT_XML
FORMAT_PARAM_NAME = "f"

# Rows read from the database at a time by the lists of the endpoints
BATCH_SIZE = 200


@dataclass
class SubsonicCall:
    # One call of an endpoint: its parameters, the session, the request and, once authenticated, the user
    params: dict[str, str]
    session: AsyncSession
    request: Request
    user: User | None

    def get_required_param(self, name: str) -> str:
        value = self.params.get(name)
        if value is None:
            raise SubsonicError(ERROR_MISSING_PARAMETER, f"Required parameter '{name}' is missing")
        return value

    def get_optional_param(self, name: str) -> str | None:
        return self.params.get(name)

    def get_int_param(self, name: str) -> int | None:
        text = self.get_optional_param(name)
        if text is None:
            return None
        return parse_int_param(name, text)

    def get_required_int_param(self, name: str) -> int:
        return parse_int_param(name, self.get_required_param(name))

    def get_user(self) -> User:
        # The router authenticates every endpoint that needs a user before it runs
        if self.user is None:
            raise ValueError("This endpoint needs an authenticated user, and the call has none")
        return self.user


def parse_int_param(name: str, text: str) -> int:
    try:
        return int(text)
    except ValueError:
        raise SubsonicError(ERROR_GENERIC, f"Parameter '{name}' is not a whole number: {text}") from None


def merge_request_params(query_params: dict[str, str], form_text: str | None) -> dict[str, str]:
    # The parameters of the query string, with those of a form body on top when there is one (POST)
    params = dict(query_params)
    if form_text is None:
        return params
    for name, value in parse_qsl(form_text, keep_blank_values=True):
        params[name] = value
    return params


async def read_request_params(request: Request) -> dict[str, str]:
    query_params = dict(request.query_params)
    form_text = None
    if request.method == "POST":
        body = await request.body()
        form_text = body.decode("utf-8")
    return merge_request_params(query_params, form_text)


def pick_response_format(params: dict[str, str]) -> str:
    # f=json or f=xml; xml when it is missing
    format_name = params.get(FORMAT_PARAM_NAME, DEFAULT_RESPONSE_FORMAT)
    if format_name not in RESPONSE_FORMATS:
        raise SubsonicError(ERROR_GENERIC, f"Unknown response format: {format_name}")
    return format_name
