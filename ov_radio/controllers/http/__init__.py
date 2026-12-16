import importlib
import inspect
import pkgutil

from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.controllers.http.http_controller import HttpController

BASE_CONTROLLERS = (HttpController, BasicCrudController)


def find_http_controllers() -> list[type[HttpController]]:
    controllers = []
    for module_info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{module_info.name}")
        for obj in vars(module).values():
            if inspect.isclass(obj) and issubclass(obj, HttpController) and obj not in BASE_CONTROLLERS and obj.__module__ == module.__name__:
                controllers.append(obj)
    return controllers
