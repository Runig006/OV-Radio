import importlib
import inspect
import pkgutil


def find_http_controllers():
    # type -> list[type[BasicCrudController]]
    from ov_radio.controllers.http.basic_crud_controller import BasicCrudController

    controllers = []
    for module_info in pkgutil.iter_modules(__path__):
        module = importlib.import_module(f"{__name__}.{module_info.name}")
        for obj in vars(module).values():
            if inspect.isclass(obj) and issubclass(obj, BasicCrudController) and obj is not BasicCrudController and obj.__module__ == module.__name__:
                controllers.append(obj)
    return controllers
