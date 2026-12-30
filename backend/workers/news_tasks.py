"""Celery tasks for the baby news show."""
import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core.config import get_settings
from workers.celery_app import celery_app


def _run(step, *args):
    """Run an async step with its own engine: pools cannot outlive a loop."""
    async def main():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        try:
            return await step(async_sessionmaker(engine, expire_on_commit=False), *args)
        finally:
            await engine.dispose()
    return asyncio.run(main())


@celery_app.task
def refresh_trends(country: str):
    from services.news.pipeline import refresh_trends as step
    return _run(step, country)


@celery_app.task
def write_script(episode_id: str):
    from services.news.pipeline import write_script as step
    _run(step, episode_id)


@celery_app.task
def render_episode(episode_id: str, provider: str):
    from services.news.pipeline import render_episode as step
    _run(step, episode_id, provider)
