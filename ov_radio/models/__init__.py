# Every model module is imported here dynamically so Alembic and SQLAlchemy see the whole metadata
import importlib
import pkgutil

for module_info in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{module_info.name}")
