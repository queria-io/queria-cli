"""Queria — query Japanese open data (data.queria.io) from Python and the CLI."""

from queria.catalog import CatalogError, columns, info, list_datasets, search, tables
from queria.core import DEFAULT_STORAGE, Connection, connect, version

__version__ = version()

__all__ = [
    "DEFAULT_STORAGE",
    "CatalogError",
    "Connection",
    "__version__",
    "columns",
    "connect",
    "info",
    "list_datasets",
    "search",
    "tables",
]
