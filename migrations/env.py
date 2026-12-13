from alembic import context

from app.db import Settings, database
from app.models import Base

settings = Settings()
if context.is_offline_mode():
    context.configure(url=settings.url.render_as_string(hide_password=False), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = database(settings).kw["bind"]
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()

