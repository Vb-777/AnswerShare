from alembic import context
from sqlalchemy import engine_from_config, pool

from answershare.db import Base, database_url

config = context.config
url = database_url()
for a, b in (("postgres://", "postgresql+psycopg://"), ("postgresql://", "postgresql+psycopg://")):
    if url.startswith(a):
        url = b + url[len(a):]
config.set_main_option("sqlalchemy.url", url)


def run():
    eng = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with eng.connect() as conn:
        context.configure(connection=conn, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
