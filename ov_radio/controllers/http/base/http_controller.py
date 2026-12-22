from fastapi import APIRouter


class HttpController:
    # Base of every controller found by find_http_controllers
    PREFIX: str = ""

    # A public controller is mounted without the session guard; it asks for the session itself where it needs it
    PUBLIC: bool = False

    def build_router(self) -> APIRouter:
        raise NotImplementedError
