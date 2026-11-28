import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ADMIN_URL = os.environ.get("TEST_ADMIN_URL", "postgresql+psycopg://answershare@127.0.0.1:5433/postgres")


@pytest.fixture(scope="session")
def pg_url():
    """A throwaway PostgreSQL database, migrated with Alembic exactly as in production."""
    from sqlalchemy import create_engine, text
    name = "as_test_" + uuid.uuid4().hex[:8]
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"create database {name}"))
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    env = {**os.environ, "DATABASE_URL": url}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True)
    os.environ["DATABASE_URL"] = url
    yield url
    with admin.connect() as c:
        c.execute(text(f"drop database if exists {name} with (force)"))
