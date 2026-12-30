from celery import Celery
from kombu import Queue
from core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "autodirector",
    broker=settings.redis_url,
    backend=settings.redis_url,
    # Without this the worker starts with no registered tasks.
    include=["workers.tasks", "workers.news_tasks"],
)

# Consume every queue tasks are routed to (the default is only "celery").
celery_app.conf.task_default_queue = "default"
celery_app.conf.task_queues = (Queue("default"), Queue("high"))

celery_app.conf.task_routes = {
    "workers.tasks.run_episode_graph": {"queue": "default"},
    "workers.tasks.upload_youtube": {"queue": "high"},
}

celery_app.conf.task_serializer = "json"
celery_app.conf.result_serializer = "json"
celery_app.conf.accept_content = ["json"]