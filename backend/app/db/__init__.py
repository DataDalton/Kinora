"""
Database module with connection pooling, repositories, and SQLAlchemy Core models.
"""

from app.db.connection import (
    ApiPool,
    ConnectionLease,
    PoolTimeout,
    get_pool,
    get_db,
    get_lease,
    close_pool,
    init_pool,
    requestDb,
    get_statement_db,
)
from app.db.exceptions import NotFoundError, DuplicateError

__all__ = [
    "ApiPool",
    "ConnectionLease",
    "PoolTimeout",
    "get_pool",
    "get_db",
    "get_lease",
    "close_pool",
    "init_pool",
    "requestDb",
    "get_statement_db",
    "NotFoundError",
    "DuplicateError",
]
