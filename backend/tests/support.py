"""Test helpers: scratch databases, migrations, and psql runs.

Every database test gets its own scratch database (`threx_test_<random>`) on the
server named by THREX_DATABASE_URL. The development database itself is never used.
"""

import os
import re
import secrets
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import URL, make_url

from threx.core.config import get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_SERVICE = "db"


def server_url() -> URL:
    return make_url(get_settings().database_url)


def _connect_kwargs(url: URL, dbname: str) -> dict[str, object]:
    return {
        "host": url.host or "localhost",
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "dbname": dbname,
        "connect_timeout": 3,
        "autocommit": True,
    }


def unreachable_reason() -> str | None:
    """None when PostgreSQL answers, otherwise why it does not."""
    url = server_url()
    try:
        with psycopg.connect(**_connect_kwargs(url, "postgres")):
            return None
    except psycopg.Error as exc:
        return f"PostgreSQL unreachable at {url.host}:{url.port or 5432}: {exc}".strip()


@contextmanager
def scratch_database() -> Iterator[URL]:
    """Create an empty database, yield its URL, and drop it afterwards."""
    base = server_url()
    name = f"threx_test_{secrets.token_hex(6)}"
    with psycopg.connect(**_connect_kwargs(base, "postgres")) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(name)
            )
        )
    try:
        yield base.set(database=name)
    finally:
        with psycopg.connect(**_connect_kwargs(base, "postgres")) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


def alembic_config(url: URL) -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url.render_as_string(hide_password=False))
    return config


def migrate(url: URL, revision: str = "head") -> None:
    command.upgrade(alembic_config(url), revision)


@dataclass(frozen=True)
class SqlTestResult:
    returncode: int
    passed: int | None
    failed: int | None
    output: str


_SUMMARY = re.compile(r"^(\d+)\|(\d+)$")


def run_sql_test_file(url: URL, path: Path) -> SqlTestResult:
    """Run a SQL violation-test file through psql and parse its summary line.

    Uses the host's psql on Linux and macOS, the compose container's otherwise.
    The file is sent on stdin, so the same call works for both.
    """
    flags = ["-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1", "-f", "-"]
    env = os.environ.copy()
    if sys.platform.startswith(("linux", "darwin")):
        cmd = [
            "psql",
            "-h",
            url.host or "localhost",
            "-p",
            str(url.port or 5432),
            "-U",
            str(url.username),
            "-d",
            str(url.database),
            *flags,
        ]
        if url.password:
            env["PGPASSWORD"] = str(url.password)
    else:
        cmd = [
            "docker",
            "compose",
            "exec",
            "-T",
            COMPOSE_SERVICE,
            "psql",
            "-U",
            str(url.username),
            "-d",
            str(url.database),
            *flags,
        ]
    proc = subprocess.run(
        cmd,
        input=path.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
        check=False,
    )
    output = proc.stdout + proc.stderr
    passed = failed = None
    for line in proc.stdout.splitlines():
        match = _SUMMARY.match(line.strip())
        if match:
            passed, failed = int(match.group(1)), int(match.group(2))
    return SqlTestResult(proc.returncode, passed, failed, output)
