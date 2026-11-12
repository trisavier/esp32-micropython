"""MySQL connection pool and transaction boundary for backend services."""

from __future__ import annotations

from contextlib import contextmanager
from threading import Lock
from typing import Any, Iterator

from mysql.connector import Error as MySQLError
from mysql.connector.pooling import MySQLConnectionPool, PooledMySQLConnection

from backend.config import get_settings


class DatabaseConfigurationError(RuntimeError):
    """The local ``.env`` does not contain usable database settings."""


class DatabaseUnavailableError(RuntimeError):
    """A configured MySQL server cannot currently be reached."""


_pool: MySQLConnectionPool | None = None
_pool_lock = Lock()


def _create_pool() -> MySQLConnectionPool:
    settings = get_settings()
    try:
        settings.validate_database_credentials()
    except ValueError as exc:
        raise DatabaseConfigurationError(str(exc)) from exc

    try:
        return MySQLConnectionPool(
            pool_name="smart_attendance_pool",
            pool_size=settings.mysql_pool_size,
            pool_reset_session=True,
            host=settings.mysql_host,
            port=settings.mysql_port,
            database=settings.mysql_database,
            user=settings.mysql_user,
            password=settings.mysql_password,
            charset="utf8mb4",
            autocommit=False,
            connection_timeout=settings.mysql_connect_timeout_seconds,
        )
    except MySQLError as exc:
        raise DatabaseUnavailableError("Unable to initialize the MySQL pool") from exc


def get_pool() -> MySQLConnectionPool:
    """Create the thread-safe Connector/Python pool lazily."""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = _create_pool()
    return _pool


def get_connection() -> PooledMySQLConnection:
    """Borrow one healthy connection and configure its session timezone."""
    connection: PooledMySQLConnection | None = None
    try:
        connection = get_pool().get_connection()
        connection.ping(reconnect=True, attempts=1, delay=0)
        settings = get_settings()
        cursor = connection.cursor()
        try:
            cursor.execute("SET time_zone = %s", (settings.mysql_session_time_zone,))
        finally:
            cursor.close()
        return connection
    except (MySQLError, DatabaseConfigurationError) as exc:
        if connection is not None:
            connection.close()
        if isinstance(exc, DatabaseConfigurationError):
            raise
        raise DatabaseUnavailableError("Unable to connect to MySQL") from exc


@contextmanager
def database_cursor(*, commit: bool = False) -> Iterator[Any]:
    """Yield a dictionary cursor and commit or rollback as one boundary."""
    connection = get_connection()
    cursor = None
    try:
        cursor = connection.cursor(dictionary=True, buffered=True)
        yield cursor
        if commit:
            connection.commit()
        else:
            connection.rollback()
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def check_database() -> dict[str, str]:
    """Execute a small query used by setup verification and diagnostics."""
    with database_cursor() as cursor:
        cursor.execute(
            """
            SELECT DATABASE() AS database_name,
                   VERSION() AS server_version,
                   @@session.time_zone AS session_time_zone
            """
        )
        row = cursor.fetchone()
    return {key: str(value) for key, value in row.items()}


if __name__ == "__main__":
    try:
        print({"success": True, "database": check_database()})
    except (DatabaseConfigurationError, DatabaseUnavailableError) as error:
        print({"success": False, "error": str(error)})
        raise SystemExit(1) from error
