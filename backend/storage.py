"""Select exactly one source of truth. Never fall back on a write failure."""
from functools import lru_cache
from backend.config import Settings, get_settings
from backend.sheets_repository import RepositoryActions, SheetsRepository
from backend.sqlite_repository import SQLiteRepository


@lru_cache(maxsize=1)
def _configured_repository(settings: Settings) -> RepositoryActions:
    settings.validate_selected_storage()
    if settings.storage_backend == "sqlite":
        return SQLiteRepository(settings, create=False)
    return SheetsRepository(settings)


def get_repository() -> RepositoryActions:
    return _configured_repository(get_settings())
