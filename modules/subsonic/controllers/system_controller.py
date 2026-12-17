from typing import Any

from ..protocol.subsonic_call import SubsonicCall

MUSIC_FOLDER_ID = 1
MUSIC_FOLDER_NAME = "OV-Radio"


async def handle_ping(call: SubsonicCall) -> dict[str, Any]:
    return {}


async def handle_get_license(call: SubsonicCall) -> dict[str, Any]:
    return {
        "license": {
            "valid": True,
        },
    }


async def handle_get_open_subsonic_extensions(call: SubsonicCall) -> dict[str, Any]:
    api_key_extension: dict[str, Any] = {
        "name": "apiKeyAuthentication",
        "versions": [1],
    }
    form_post_extension: dict[str, Any] = {
        "name": "formPost",
        "versions": [1],
    }
    return {
        "openSubsonicExtensions": [api_key_extension, form_post_extension],
    }


async def handle_get_music_folders(call: SubsonicCall) -> dict[str, Any]:
    folder: dict[str, Any] = {
        "id": MUSIC_FOLDER_ID,
        "name": MUSIC_FOLDER_NAME,
    }
    return {
        "musicFolders": {
            "musicFolder": [folder],
        },
    }
