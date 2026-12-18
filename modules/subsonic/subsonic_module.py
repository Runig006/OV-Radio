from fastapi import APIRouter

from ov_radio.modules.module import Module

from .controllers.subsonic_router import SubsonicRouter


class SubsonicModule(Module):
    # OpenSubsonic server: the library of OV-Radio for the players, through the API keys of the users
    ACCEPTS_API_KEYS: bool = True

    # region Module

    def build_routers(self) -> list[APIRouter]:
        router = SubsonicRouter(self.api_keys)
        return [router.build_router()]

    # endregion
