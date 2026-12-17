from typing import TYPE_CHECKING

from ov_radio.models.user import Permission, User

from .subsonic_call import SubsonicCall
from .subsonic_error import (
    ERROR_API_KEY_AND_USER,
    ERROR_INVALID_API_KEY,
    ERROR_MISSING_PARAMETER,
    ERROR_NOT_AUTHORIZED,
    ERROR_WRONG_CREDENTIALS,
    SubsonicError,
)

if TYPE_CHECKING:
    from ov_radio.modules.module_key_access import ModuleKeyAccess

# A password sent as hexadecimal of its UTF-8 bytes, the way some clients send it
ENCODED_PASSWORD_PREFIX = "enc:"
WRONG_CREDENTIALS_MESSAGE = "Wrong username or password"


async def authenticate_subsonic_call(call: SubsonicCall, api_keys: ModuleKeyAccess) -> User:
    # The user of the call, who must be allowed to view the library. The core binds api_keys to this module, so only
    # the keys with the module switched on are taken
    user = await find_user_of_call(call, api_keys)
    if not user.can(Permission.LIBRARY_VIEW):
        raise SubsonicError(ERROR_NOT_AUTHORIZED, "The user is not allowed to view the library")
    return user


async def find_user_of_call(call: SubsonicCall, api_keys: ModuleKeyAccess) -> User:
    # apiKey alone, or u with t and s (token), or u with p (password, plain or enc:hex)
    api_key = call.get_optional_param("apiKey")
    user_name = call.get_optional_param("u")
    if api_key is not None and user_name is not None:
        raise SubsonicError(ERROR_API_KEY_AND_USER, "Send either apiKey or u, not both")
    if api_key is not None:
        return await find_user_by_api_key(call, api_key, api_keys)
    if user_name is None:
        raise SubsonicError(ERROR_MISSING_PARAMETER, "Required parameter 'u' or 'apiKey' is missing")
    token = call.get_optional_param("t")
    if token is not None:
        salt = call.get_required_param("s")
        return await find_user_by_token(call, user_name, token, salt, api_keys)
    password = call.get_optional_param("p")
    if password is None:
        raise SubsonicError(ERROR_MISSING_PARAMETER, "Required parameter 't' or 'p' is missing")
    return await find_user_by_password(call, user_name, password, api_keys)


async def find_user_by_api_key(call: SubsonicCall, api_key: str, api_keys: ModuleKeyAccess) -> User:
    user = await api_keys.find_user(call.session, api_key)
    if user is None:
        raise SubsonicError(ERROR_INVALID_API_KEY, "Invalid API key")
    return user


async def find_user_by_token(
    call: SubsonicCall,
    user_name: str,
    token: str,
    salt: str,
    api_keys: ModuleKeyAccess,
) -> User:
    # The token is md5(key + salt) of one of the keys of the user; the core checks it, the keys never leave it
    user = await api_keys.find_user_by_token(call.session, user_name, token, salt)
    if user is None:
        raise SubsonicError(ERROR_WRONG_CREDENTIALS, WRONG_CREDENTIALS_MESSAGE)
    return user


async def find_user_by_password(
    call: SubsonicCall,
    user_name: str,
    password: str,
    api_keys: ModuleKeyAccess,
) -> User:
    # The password is one of the keys of the user, and the key must belong to the user of u
    api_key = decode_password(password)
    user = await api_keys.find_user(call.session, api_key)
    if user is None or user.name != user_name:
        raise SubsonicError(ERROR_WRONG_CREDENTIALS, WRONG_CREDENTIALS_MESSAGE)
    return user


def decode_password(password: str) -> str:
    if password.startswith(ENCODED_PASSWORD_PREFIX):
        return decode_encoded_password(password)
    else:
        return password


def decode_encoded_password(password: str) -> str:
    hex_text = password[len(ENCODED_PASSWORD_PREFIX):]
    try:
        return bytes.fromhex(hex_text).decode("utf-8")
    except ValueError:
        raise SubsonicError(ERROR_WRONG_CREDENTIALS, WRONG_CREDENTIALS_MESSAGE) from None
