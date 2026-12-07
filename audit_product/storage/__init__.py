"""Public persistence API for product services."""

from .dao import ProductStore, UnitSpec
from .db import initialize_schema, open_database

__all__ = ["ProductStore", "UnitSpec", "initialize_schema", "open_database"]
