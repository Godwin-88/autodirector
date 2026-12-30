"""Background steps: refresh trends, write a script, render an episode."""
import asyncio
import math
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable, Dict, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload

from core.config import get_settings
from core.logging import get_logger
from models.news import (
    NewsCharacter, NewsEpisode, NewsShot, NewsShow, NewsTopic,
)
from services.news import render
from services.news.countries import get_country
from services.news.media import MediaStore
from services.news.script_writer import ScriptWriter
from services.news.trends import TrendFinder

logger = get_logger("news.pipeline")

# Always added, whatever the show's own style text says.
CARTOON_STYLE = (
    "Stylised 3D animated cartoon, clearly a cartoon caricature and never "
    "photorealistic. Fully clothed baby character with an oversized head and "
    "big expressive eyes. Playful, innocent, brightly lit."
)
NEGATIVE_PROMPT = (
    "photorealistic, realistic human, live action, real photograph, weapon, "
    "blood, violence, nudity, on-screen text, subtitles, logo, flag burning, "
    "extra limbs, distorted face"
)
Speaker = Callable[[str, str, int, int, Path], Awaitable[None]]


async def refresh_trends(sessions: async_sessionmaker, country_code: str,
                         finder: Optional[TrendFinder] = None) -> Dict[str, str]:
    """Fetch trends and store ranked topics. Returns the status per source."""
    country = get_country(country_code)
    async with sessions() as db:
        rows = (await db.execute(
            select(NewsCharacter.based_on, NewsCharacter.aliases)
            .join(NewsShow).where(NewsShow.country == country.code)
        )).all()
        names = [n for based_on, aliases in rows
                 for n in [based_on, *(aliases or [])] if n]
        report = await (finder or TrendFinder()).find(country, names)
        if report.topics:
            # One batch per refresh; episodes keep their own copy of the facts
            await db.execute(delete(NewsTopic).where(
                NewsTopic.country == country.code))
            fetched_at = datetime.now(timezone.utc)
            for topic in report.topics:
                db.add(NewsTopic(
                    country=country.code, title=topic.title,
                    keywords=topic.keywords,
                    articles=[{
                        "title": a.title, "source": a.source, "url": a.url,
                        "published_at": a.published_at.isoformat() if a.published_at else None,
                    } for a in topic.articles],
                    trending_on=topic.trending_on, source_count=topic.source_count,
                    score=topic.score, blocked_reason=topic.blocked_reason,
                    fetched_at=fetched_at,
                ))
            await db.commit()
    logger.info("trends_refreshed", country=country.code,
                topics=len(report.topics), sources=report.sources)
    return report.sources


async def write_script(sessions: async_sessionmaker, episode_id: str,
                       writer: Optional[ScriptWriter] = None) -> None:
    async with sessions() as db:
        episode = await _load(db, episode_id)
        show = episode.show
        try:
            script = await (writer or ScriptWriter()).write(
                show={k: getattr(show, k) for k in
                      ("name", "premise", "location", "language", "running_gags")},
                cast=[{k: getattr(c, k) for k in
                       ("name", "based_on", "camp", "personality")}
                      for c in show.characters],
                topic=episode.topic, facts=episode.facts,
                target_secs=episode.target_secs,
            )
        except Exception as e:
            logger.error("script_failed", episode_id=episode_id, error=str(e))
            episode.status, episode.error = "failed", f"Script: {str(e)[:500]}"
            await db.commit()
            return
        episode.shots = [
            NewsShot(position=n, **shot.model_dump())
            for n, shot in enumerate(script.draft.shots, 1)
        ]
        episode.title = script.draft.title
        episode.post_text = script.draft.post_text
        episode.hashtags = [h.lstrip("#").replace(" ", "")
                            for h in script.draft.hashtags][:8]
        episode.issues, episode.teased = script.issues, script.teased
        episode.status, episode.error = "review", None
        await db.commit()


async def render_episode(sessions: async_sessionmaker, episode_id: str,
                         provider_name: str, store: Optional[MediaStore] = None,
                         speaker: Speaker = render.speak, provider=None) -> None:
    """Render the missing shots with a provider, then assemble the video.

    Finished shots are saved one by one, so a retry only redoes what failed.
    """
    store = store or MediaStore()
    paid = provider_name == "wan"
    key_field = "wan_key" if paid else "preview_key"
    if paid and provider is None:
        from services.generation.providers import get_video_gen_provider
        provider = get_video_gen_provider("wan")

    async with sessions() as db:
        episode = await _load(db, episode_id)
        show = episode.show
        cast = {c.name: c for c in show.characters}
        limit = asyncio.Semaphore(
            get_settings().news_render_concurrency if paid else 2)
        db_lock = asyncio.Lock()

        async def render_shot(shot: NewsShot):
            async with limit:
                try:
                    key = await _render_shot(
                        episode, shot, cast[shot.speaker], show, store, speaker,
                        provider if paid else None)
                    error = None
                except Exception as e:
                    logger.error("shot_failed", shot=shot.position, error=str(e))
                    key, error = None, str(e)[:500] or type(e).__name__
            async with db_lock:
                setattr(shot, key_field, key)
                shot.error = error
                # Shows progress, and lets the API spot a dead worker
                episode.updated_at = datetime.now(timezone.utc)
                await db.commit()

        try:
            await asyncio.gather(*(
                render_shot(s) for s in episode.shots if not getattr(s, key_field)))
            failed = [s.position for s in episode.shots if not getattr(s, key_field)]
            if failed:
                raise render.RenderError(
                    "Shots failed: " + ", ".join(map(str, failed)))
            with tempfile.TemporaryDirectory() as tmp:
                clips = [(await store.fetch(getattr(s, key_field)), s.line)
                         for s in episode.shots]
                music = await store.fetch(show.music_key) if show.music_key else None
                kind = "final" if paid else "preview"
                key = f"news/{episode.id}/{kind}_{uuid.uuid4().hex[:8]}.mp4"
                episode.duration_secs = await render.assemble(
                    clips, music, Path(tmp), store.local(key))
                await store.save(key)
            setattr(episode, f"{kind}_key", key)
            episode.status, episode.error = "done", None
        except Exception as e:
            logger.error("render_failed", episode_id=episode_id, error=str(e))
            episode.status, episode.error = "failed", str(e)[:500]
        await db.commit()


async def _render_shot(episode, shot, character, show, store, speaker, provider) -> str:
    base = f"news/{episode.id}/shot{shot.position:03d}_{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "voice.mp3"
        await speaker(shot.line, character.voice, character.rate, character.pitch, raw)
        voice_key = f"{base}_voice.wav"
        voice = store.local(voice_key)
        seconds = await render.pad_voice(raw, voice)
        clip = Path(tmp) / "clip.mp4"

        if provider:
            await store.save(voice_key)
            await provider.generate_talking_shot(
                image_url=store.public_url(character.image_key),
                audio_url=store.public_url(voice_key),
                prompt=build_shot_prompt(show, shot),
                negative_prompt=NEGATIVE_PROMPT,
                output_path=str(clip),
                duration_secs=min(15, max(2, math.ceil(seconds))),
            )
        else:
            if character.image_key:
                image = await store.fetch(character.image_key)
            else:
                image = Path(tmp) / "card.png"
                render.placeholder_image(character.name, image)
            await render.preview_clip(image, seconds, clip)

        key = f"{base}.mov"
        await render.finish_shot(clip, voice, seconds, store.local(key))
    return await store.save(key)


def build_shot_prompt(show: NewsShow, shot: NewsShot) -> str:
    """Video prompt. ``based_on`` (the real person's name) is never sent."""
    return " ".join(filter(None, [
        CARTOON_STYLE,
        show.style_prompt,
        f"{shot.camera}." if shot.camera else "",
        f"Setting: {show.location}." if show.location else "",
        f"The baby talks with lively lip movement. {shot.action}".strip(),
    ]))


async def _load(db, episode_id: str) -> NewsEpisode:
    return (await db.execute(
        select(NewsEpisode).where(NewsEpisode.id == uuid.UUID(str(episode_id)))
        .options(selectinload(NewsEpisode.shots),
                 selectinload(NewsEpisode.show).selectinload(NewsShow.characters))
    )).scalar_one()


STALE_AFTER = timedelta(minutes=30)
