import importlib
import inspect
import pkgutil

from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.controllers.http.base.shared_crud_controller import SharedCrudController

BASE_CONTROLLERS = (HttpController, BasicCrudController, MergeableCrudController, SharedCrudController)


def find_http_controllers() -> list[type[HttpController]]:
    controllers = []
    # The controllers are grouped in packages by what they handle; every module of every package is looked into
    for module_info in pkgutil.walk_packages(__path__, f"{__name__}."):
        if module_info.ispkg:
            continue
        module = importlib.import_module(module_info.name)
        for obj in vars(module).values():
            if inspect.isclass(obj) and issubclass(obj, HttpController) and obj not in BASE_CONTROLLERS and obj.__module__ == module.__name__:
                controllers.append(obj)
    return controllers
