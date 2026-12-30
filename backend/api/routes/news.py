"""Baby news admin API, plus the public landing page and tracked links."""
import csv
import html
import io
import re
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import quote

from fastapi import (
    APIRouter, Depends, File, Form, Header, HTTPException, UploadFile,
)
from fastapi.responses import (
    FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse,
)
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.config import get_settings
from core.database import get_db
from core.logging import get_logger
from models.news import (
    NewsCharacter, NewsEpisode, NewsLead, NewsLink, NewsShow, NewsTopic,
)
from services.news.countries import COUNTRIES, get_country
from services.news.media import MediaStore
from services.news.pipeline import STALE_AFTER
from services.news.rules import (
    MAX_SECS, MIN_SECS, balance_warning, billed_secs, check_script, estimate_secs,
    topic_block_reason,
)
from services.news.trends import MIN_SOURCES

logger = get_logger("news.api")

# Every write commits before replying: with newer FastAPI versions the shared
# session dependency commits only after the response, so a page that reloads at
# once would read old data.
PLATFORMS = ("tiktok", "instagram", "facebook", "youtube")
MAX_UPLOAD_BYTES = 20_000_000
DEFAULT_STYLE = (
    "Vertical framing, baby centred with headroom, soft studio light, "
    "bright toy colours."
)


def require_admin(x_admin_key: str = Header("")):
    """Check the admin key. Open only while no key is configured (local use)."""
    expected = get_settings().admin_api_key
    if expected and not secrets.compare_digest(x_admin_key.encode(), expected.encode()):
        raise HTTPException(401, "Admin key missing or wrong")


router = APIRouter(dependencies=[Depends(require_admin)])
public_router = APIRouter()


# ── Helpers ──────────────────────────────────────────────────────────────

async def _get(db: AsyncSession, model, item_id: uuid.UUID, *options):
    item = (await db.execute(
        select(model).where(model.id == item_id).options(*options)
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(404, f"{model.__name__.removeprefix('News')} not found")
    return item


async def _get_episode(db, episode_id) -> NewsEpisode:
    return await _get(
        db, NewsEpisode, episode_id,
        selectinload(NewsEpisode.shots), selectinload(NewsEpisode.links),
        selectinload(NewsEpisode.show).selectinload(NewsShow.characters))


def _check_url(value: str) -> str:
    value = value.strip()
    if value and not re.match(r"https?://[^\s/]+", value):
        raise HTTPException(422, "The website must start with http:// or https://")
    return value


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is over 20 MB")
    return data


def _character_json(c: NewsCharacter) -> dict:
    return {
        "id": str(c.id), "name": c.name, "based_on": c.based_on,
        "aliases": c.aliases, "camp": c.camp, "personality": c.personality,
        "voice": c.voice, "rate": c.rate, "pitch": c.pitch,
        "has_image": bool(c.image_key), "image_version": c.image_key,
    }


def _show_json(s: NewsShow) -> dict:
    return {
        "id": str(s.id), "name": s.name, "country": s.country,
        "premise": s.premise, "location": s.location, "language": s.language,
        "style_prompt": s.style_prompt, "running_gags": s.running_gags,
        "destination_url": s.destination_url, "has_music": bool(s.music_key),
        "landing_url": f"{_public_base()}/p/{s.id}",
        "characters": [_character_json(c) for c in s.characters],
    }


def _public_base() -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/v1/news"


def _is_stale(e: NewsEpisode) -> bool:
    updated = e.updated_at
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - updated > STALE_AFTER


def _episode_json(e: NewsEpisode) -> dict:
    tags = " ".join(f"#{h}" for h in e.hashtags)
    return {
        "id": str(e.id), "topic": e.topic, "facts": e.facts, "sources": e.sources,
        "status": e.status, "stale": e.status in ("writing", "rendering") and _is_stale(e),
        "title": e.title, "post_text": e.post_text, "hashtags": e.hashtags,
        "issues": e.issues, "teased": e.teased, "provider": e.provider,
        "has_preview": bool(e.preview_key), "has_final": bool(e.final_key),
        "video_version": e.final_key or e.preview_key,
        "estimated_secs": round(estimate_secs([s.line for s in e.shots])),
        # What a paid render would still have to generate
        "unpaid_secs": billed_secs([s.line for s in e.shots if not s.wan_key]),
        "duration_secs": e.duration_secs, "error": e.error,
        "created_at": e.created_at.isoformat(),
        "shots": [{
            "id": str(s.id), "position": s.position, "speaker": s.speaker,
            "line": s.line, "action": s.action, "camera": s.camera,
            "preview_ready": bool(s.preview_key), "final_ready": bool(s.wan_key),
            "error": s.error,
        } for s in e.shots],
        "links": [{
            "platform": l.platform, "url": f"{_public_base()}/go/{l.code}",
            "clicks": l.clicks, "signups": l.signups, "views": l.views,
            "post": f"{e.post_text}\n\n{_public_base()}/go/{l.code}\n\n{tags}".strip(),
        } for l in e.links],
    }


# ── Shows and cast ───────────────────────────────────────────────────────

class ShowBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    country: str = "KE"
    premise: str = Field("", max_length=2000)
    location: str = Field("", max_length=1000)
    language: str = Field("English", max_length=80)
    style_prompt: str = Field(DEFAULT_STYLE, max_length=2000)
    running_gags: str = Field("", max_length=2000)
    destination_url: str = Field("", max_length=1000)


class CharacterBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    based_on: str = Field("", max_length=120)
    aliases: List[str] = Field([], max_length=10)
    camp: str = Field("", max_length=80)
    personality: str = Field("", max_length=1000)
    voice: str = "en-KE-ChilembaNeural"
    rate: int = Field(0, ge=-50, le=50)
    pitch: int = Field(40, ge=-100, le=100)


@router.get("/countries")
async def list_countries():
    return [{"code": c.code, "name": c.name, "voices": c.voices}
            for c in COUNTRIES.values()]


@router.get("/shows")
async def list_shows(db: AsyncSession = Depends(get_db)):
    shows = (await db.execute(
        select(NewsShow).options(selectinload(NewsShow.characters))
        .order_by(NewsShow.created_at)
    )).scalars().all()
    return [_show_json(s) for s in shows]


def _apply_show(show: NewsShow, body: ShowBody):
    try:
        country = get_country(body.country)
    except ValueError as e:
        raise HTTPException(422, str(e))
    for name, value in body.model_dump().items():
        setattr(show, name, value)
    show.country = country.code
    show.destination_url = _check_url(body.destination_url)


@router.post("/shows", status_code=201)
async def create_show(body: ShowBody, db: AsyncSession = Depends(get_db)):
    show = NewsShow(id=uuid.uuid4(), characters=[])
    _apply_show(show, body)
    db.add(show)
    await db.commit()
    return _show_json(show)


@router.put("/shows/{show_id}")
async def update_show(show_id: uuid.UUID, body: ShowBody, db: AsyncSession = Depends(get_db)):
    show = await _get(db, NewsShow, show_id, selectinload(NewsShow.characters))
    _apply_show(show, body)
    await db.commit()
    return _show_json(show)


@router.post("/shows/{show_id}/music")
async def upload_music(show_id: uuid.UUID, file: UploadFile = File(...),
                       db: AsyncSession = Depends(get_db)):
    from services.news.render import RenderError, run
    show = await _get(db, NewsShow, show_id, selectinload(NewsShow.characters))
    data = await _read_upload(file)
    store = MediaStore()
    raw = store.local(f"news/shows/{show.id}/upload_{uuid.uuid4().hex[:8]}")
    key = f"news/shows/{show.id}/music_{uuid.uuid4().hex[:8]}.mp3"
    raw.write_bytes(data)
    try:
        # Re-encoding proves the upload really is audio
        await run("ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file",
                  "-i", str(raw), "-vn", "-t", "300", "-b:a", "192k",
                  str(store.local(key)))
    except RenderError:
        raise HTTPException(422, "That file is not readable audio")
    finally:
        raw.unlink(missing_ok=True)
    show.music_key = await store.save(key)
    await db.commit()
    return _show_json(show)


async def _save_character(db, character, body: CharacterBody):
    for name, value in body.model_dump().items():
        setattr(character, name, value)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, f"The show already has a \"{body.name}\"")
    return _character_json(character)


@router.post("/shows/{show_id}/characters", status_code=201)
async def create_character(show_id: uuid.UUID, body: CharacterBody,
                           db: AsyncSession = Depends(get_db)):
    await _get(db, NewsShow, show_id)
    character = NewsCharacter(id=uuid.uuid4(), show_id=show_id)
    db.add(character)
    return await _save_character(db, character, body)


@router.put("/characters/{character_id}")
async def update_character(character_id: uuid.UUID, body: CharacterBody,
                           db: AsyncSession = Depends(get_db)):
    character = await _get(db, NewsCharacter, character_id)
    return await _save_character(db, character, body)


@router.delete("/characters/{character_id}", status_code=204)
async def delete_character(character_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    await db.delete(await _get(db, NewsCharacter, character_id))
    await db.commit()


@router.post("/characters/{character_id}/image")
async def upload_character_image(
    character_id: uuid.UUID, file: UploadFile = File(...),
    is_cartoon: bool = Form(False), db: AsyncSession = Depends(get_db),
):
    """Store the cartoon picture that every shot of this character starts from."""
    if not is_cartoon:
        raise HTTPException(
            422, "Confirm the picture is a cartoon, not a photo or a realistic likeness")
    character = await _get(db, NewsCharacter, character_id)
    data = await _read_upload(file)
    try:
        image = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP"))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, "Upload a PNG, JPEG or WebP picture")
    if min(image.size) < 480:
        raise HTTPException(422, "The picture is too small; use at least 720 x 1280")
    image.thumbnail((2160, 2160))
    store = MediaStore()
    key = f"news/characters/{character.id}_{uuid.uuid4().hex[:8]}.png"
    image.convert("RGB").save(store.local(key))
    character.image_key = await store.save(key)
    await db.commit()
    return _character_json(character)


@router.get("/characters/{character_id}/image")
async def get_character_image(character_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    character = await _get(db, NewsCharacter, character_id)
    return await _file(character.image_key, "image/png")


async def _file(key: Optional[str], media_type: str, filename: Optional[str] = None):
    try:
        if key:
            return FileResponse(await MediaStore().fetch(key), media_type=media_type,
                                filename=filename)
    except FileNotFoundError:
        pass
    raise HTTPException(404, "File not found")


# ── Trends ───────────────────────────────────────────────────────────────

@router.post("/trends/{country}/refresh", status_code=202)
async def refresh_trends(country: str):
    try:
        code = get_country(country).code
    except ValueError as e:
        raise HTTPException(404, str(e))
    from workers.news_tasks import refresh_trends as task
    return {"task_id": task.delay(code).id}


@router.get("/trends/tasks/{task_id}")
async def trend_task(task_id: uuid.UUID):
    """Progress of a refresh, with what each source returned."""
    from workers.celery_app import celery_app
    result = celery_app.AsyncResult(str(task_id))
    return {
        "done": result.ready(),
        "ok": result.successful(),
        "sources": result.result if result.successful() else {},
    }


@router.get("/trends/{country}")
async def list_trends(country: str, db: AsyncSession = Depends(get_db)):
    topics = (await db.execute(
        select(NewsTopic).where(NewsTopic.country == country.upper())
        .order_by(NewsTopic.blocked_reason.isnot(None), NewsTopic.score.desc())
    )).scalars().all()
    return [{
        "id": str(t.id), "title": t.title, "keywords": t.keywords,
        "articles": t.articles, "trending_on": t.trending_on,
        "source_count": t.source_count, "score": t.score,
        "blocked_reason": t.blocked_reason,
        "usable": not t.blocked_reason and t.source_count >= MIN_SOURCES,
        "fetched_at": t.fetched_at.isoformat(),
    } for t in topics]


# ── Episodes ─────────────────────────────────────────────────────────────

class EpisodeBody(BaseModel):
    topic_id: Optional[uuid.UUID] = None
    topic: str = Field("", max_length=500)
    facts: str = Field("", max_length=8000)
    target_secs: int = Field(75, ge=MIN_SECS, le=MAX_SECS)


@router.get("/shows/{show_id}/episodes")
async def list_episodes(show_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    episodes = (await db.execute(
        select(NewsEpisode).where(NewsEpisode.show_id == show_id)
        .order_by(NewsEpisode.created_at.desc())
    )).scalars().all()
    totals: dict = {}
    camps = (await db.execute(
        select(NewsCharacter.camp).where(
            NewsCharacter.show_id == show_id, NewsCharacter.camp != "").distinct()
    )).scalars().all()
    for camp in camps:
        totals[camp] = 0
    for e in episodes:
        if e.approved_at:
            for camp, count in e.teased.items():
                totals[camp] = totals.get(camp, 0) + count
    return {
        "episodes": [{
            "id": str(e.id), "title": e.title or e.topic, "status": e.status,
            "has_final": bool(e.final_key), "created_at": e.created_at.isoformat(),
        } for e in episodes],
        "balance": {"jokes": totals, "warning": balance_warning(totals)},
    }


@router.post("/shows/{show_id}/episodes", status_code=201)
async def create_episode(show_id: uuid.UUID, body: EpisodeBody,
                         db: AsyncSession = Depends(get_db)):
    """Start a script from a trending topic, or from facts typed in by hand."""
    show = await _get(db, NewsShow, show_id, selectinload(NewsShow.characters))
    if len(show.characters) < 2:
        raise HTTPException(422, "Add at least two characters first")
    topic, facts, sources = body.topic.strip(), body.facts.strip(), []
    if body.topic_id:
        trend = await _get(db, NewsTopic, body.topic_id)
        if trend.source_count < MIN_SOURCES:
            raise HTTPException(422, "This topic has only one news source so far")
        topic = topic or trend.title
        sources = trend.articles
        headlines = "\n".join(f"- {a['title']} ({a['source']})" for a in sources)
        facts = f"{facts}\n\nHeadlines:\n{headlines}".strip()
    if not topic or not facts:
        raise HTTPException(422, "Give a topic and the facts behind it")
    reason = topic_block_reason([topic, facts])
    if reason:
        raise HTTPException(422, f"This topic breaks the show's rules: {reason}")

    episode = NewsEpisode(
        id=uuid.uuid4(), show_id=show.id, topic_id=body.topic_id, topic=topic,
        facts=facts, sources=sources, target_secs=body.target_secs, status="writing",
        links=[NewsLink(platform=p, code=secrets.token_urlsafe(6)) for p in PLATFORMS],
    )
    db.add(episode)
    # Commit before queueing, or the worker may look for a row that is not there
    await db.commit()
    from workers.news_tasks import write_script
    write_script.delay(str(episode.id))
    return {"id": str(episode.id), "status": episode.status}


@router.get("/episodes/{episode_id}")
async def get_episode(episode_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    return _episode_json(await _get_episode(db, episode_id))


@router.delete("/episodes/{episode_id}", status_code=204)
async def delete_episode(episode_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    await db.delete(await _get(db, NewsEpisode, episode_id))
    await db.commit()


def _require_idle(episode: NewsEpisode):
    if episode.status in ("writing", "rendering") and not _is_stale(episode):
        raise HTTPException(409, f"The episode is {episode.status}; wait for it to finish")


@router.post("/episodes/{episode_id}/rewrite", status_code=202)
async def rewrite_episode(episode_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Ask for a fresh script. Replaces the current shots."""
    episode = await _get_episode(db, episode_id)
    _require_idle(episode)
    episode.status, episode.error, episode.approved_at = "writing", None, None
    episode.preview_key = episode.final_key = None
    episode.updated_at = datetime.now(timezone.utc)
    await db.commit()
    from workers.news_tasks import write_script
    write_script.delay(str(episode.id))
    return {"status": "writing"}


class ShotBody(BaseModel):
    speaker: str = Field(max_length=80)
    line: str = Field(min_length=1, max_length=400)
    action: str = Field("", max_length=500)
    camera: str = Field("medium close-up", max_length=120)


def _recheck(episode: NewsEpisode):
    """Re-run the word checks after an edit; keep the AI reviewer's notes."""
    shots = sorted(episode.shots, key=lambda s: s.position)
    for number, shot in enumerate(shots, 1):
        shot.position = number
    camps = {c.name: c.camp for c in episode.show.characters}
    found = check_script(
        [{"speaker": s.speaker, "line": s.line, "action": s.action} for s in shots],
        camps, episode.teased)
    episode.issues = found + [i for i in episode.issues if i.get("source") == "ai"]
    episode.status, episode.approved_at = "review", None
    # The finished videos no longer match the script
    episode.preview_key = episode.final_key = None


async def _edit(db, episode_id, shot_id):
    episode = await _get_episode(db, episode_id)
    _require_idle(episode)
    for shot in episode.shots:
        if shot.id == shot_id:
            return episode, shot
    raise HTTPException(404, "Shot not found")


@router.put("/episodes/{episode_id}/shots/{shot_id}")
async def update_shot(episode_id: uuid.UUID, shot_id: uuid.UUID, body: ShotBody,
                      db: AsyncSession = Depends(get_db)):
    """Edit a shot. Saving also discards its clip, so it is made again."""
    episode, shot = await _edit(db, episode_id, shot_id)
    for name, value in body.model_dump().items():
        setattr(shot, name, value)
    shot.preview_key = shot.wan_key = shot.error = None
    _recheck(episode)
    await db.commit()
    return _episode_json(episode)


@router.delete("/episodes/{episode_id}/shots/{shot_id}")
async def delete_shot(episode_id: uuid.UUID, shot_id: uuid.UUID,
                      db: AsyncSession = Depends(get_db)):
    episode, shot = await _edit(db, episode_id, shot_id)
    if len(episode.shots) == 1:
        raise HTTPException(422, "An episode needs at least one shot")
    episode.shots.remove(shot)
    _recheck(episode)
    await db.commit()
    return _episode_json(episode)


class RenderBody(BaseModel):
    provider: Literal["preview", "wan"] = "preview"


@router.post("/episodes/{episode_id}/approve", status_code=202)
async def approve_episode(episode_id: uuid.UUID, body: RenderBody,
                          db: AsyncSession = Depends(get_db)):
    """Approve the script and render it: a free rough cut, or the paid final."""
    episode = await _get_episode(db, episode_id)
    _require_idle(episode)
    if not episode.shots:
        raise HTTPException(409, "There is no script to approve yet")
    blocking = [i["message"] for i in episode.issues if i["severity"] == "block"]
    if blocking:
        raise HTTPException(422, "Fix these first: " + "; ".join(blocking))
    # The cast can change after the script was checked
    cast = {c.name: c for c in episode.show.characters}
    speakers = sorted({s.speaker for s in episode.shots})
    gone = [name for name in speakers if name not in cast]
    if gone:
        raise HTTPException(422, "Not in the cast any more: " + ", ".join(gone))
    if body.provider == "wan":
        problems = []
        if not get_settings().wan_api_key:
            problems.append("WAN_API_KEY is not set")
        if not MediaStore().remote:
            problems.append("Backblaze B2 is not set up (Wan reads pictures and voices from it)")
        missing = [n for n in speakers if not cast[n].image_key]
        if missing:
            problems.append("No picture for " + ", ".join(missing))
        if problems:
            raise HTTPException(422, "; ".join(problems))

    now = datetime.now(timezone.utc)
    # Compare-and-set, so a double click cannot start (and pay for) two renders
    claimed = await db.execute(
        update(NewsEpisode)
        .where(NewsEpisode.id == episode.id,
               NewsEpisode.status == episode.status,
               NewsEpisode.updated_at == episode.updated_at)
        .values(status="rendering", provider=body.provider, error=None,
                approved_at=now, updated_at=now)
        .execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise HTTPException(409, "The episode is already being rendered")
    await db.commit()
    from workers.news_tasks import render_episode
    render_episode.delay(str(episode_id), body.provider)
    return {"status": "rendering", "provider": body.provider}


@router.get("/episodes/{episode_id}/video/{kind}")
async def get_video(episode_id: uuid.UUID, kind: Literal["preview", "final"],
                    db: AsyncSession = Depends(get_db)):
    episode = await _get(db, NewsEpisode, episode_id)
    slug = re.sub(r"[^a-z0-9]+", "-", episode.title.lower()).strip("-")[:60] or "episode"
    return await _file(getattr(episode, f"{kind}_key"), "video/mp4", f"{slug}-{kind}.mp4")


class ViewsBody(BaseModel):
    views: int = Field(ge=0, le=2_000_000_000)


@router.put("/episodes/{episode_id}/views/{platform}")
async def set_views(episode_id: uuid.UUID, platform: Literal[PLATFORMS], body: ViewsBody,
                    db: AsyncSession = Depends(get_db)):
    changed = await db.execute(
        update(NewsLink).where(NewsLink.episode_id == episode_id,
                               NewsLink.platform == platform)
        .values(views=body.views))
    if changed.rowcount != 1:
        raise HTTPException(404, "Episode not found")
    await db.commit()
    return {"views": body.views}


@router.get("/shows/{show_id}/leads.csv")
async def export_leads(show_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Email sign-ups. Personal data, so never served without an admin key."""
    if not get_settings().admin_api_key:
        raise HTTPException(403, "Set ADMIN_API_KEY before exporting sign-ups")
    leads = (await db.execute(
        select(NewsLead).where(NewsLead.show_id == show_id, NewsLead.consent)
        .order_by(NewsLead.created_at))).scalars().all()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "source", "signed_up_at"])
    for lead in leads:
        # A leading quote stops spreadsheets running a cell as a formula
        email = "'" + lead.email if lead.email[0] in "=+-@" else lead.email
        writer.writerow([email, lead.source_code or "", lead.created_at.isoformat()])
    return PlainTextResponse(out.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="leads.csv"'})


@router.delete("/shows/{show_id}/leads", status_code=204)
async def remove_lead(show_id: uuid.UUID, email: str, db: AsyncSession = Depends(get_db)):
    """Honour a request to be taken off the list."""
    await db.execute(delete(NewsLead).where(
        NewsLead.show_id == show_id, NewsLead.email == email.strip().lower()))
    await db.commit()


# ── Public: tracked links and landing page ───────────────────────────────

@public_router.get("/go/{code}")
async def follow_link(code: str, db: AsyncSession = Depends(get_db)):
    """Count the click, then send the visitor to the show's website."""
    row = (await db.execute(
        select(NewsShow.id, NewsShow.destination_url)
        .join(NewsEpisode, NewsEpisode.show_id == NewsShow.id)
        .join(NewsLink, NewsLink.episode_id == NewsEpisode.id)
        .where(NewsLink.code == code))).first()
    if row is None:
        raise HTTPException(404, "Link not found")
    await db.execute(update(NewsLink).where(NewsLink.code == code)
                     .values(clicks=NewsLink.clicks + 1))
    await db.commit()
    target = row.destination_url or f"{_public_base()}/p/{row.id}?ref={quote(code)}"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


_PAGE = (Path(__file__).parent / "news_landing.html").read_text(encoding="utf-8")
_PAGE_HEADERS = {
    "Content-Security-Policy":
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}


def _landing(show: NewsShow, ref: str, message: str = "", status: int = 200):
    link = ""
    if show.destination_url:
        link = (f'<a class="button" href="{html.escape(show.destination_url)}">'
                "Visit our website</a>")
    page = _PAGE
    for name, value in {
        "NAME": html.escape(show.name), "PREMISE": html.escape(show.premise),
        "LINK": link, "REF": html.escape(ref[:16]), "ACTION": f"/api/v1/news/p/{show.id}",
        "MESSAGE": f'<p class="message" role="status">{html.escape(message)}</p>' if message else "",
    }.items():
        page = page.replace("{{" + name + "}}", value)
    return HTMLResponse(page, status_code=status, headers=_PAGE_HEADERS)


@public_router.get("/p/{show_id}", response_class=HTMLResponse)
async def landing_page(show_id: uuid.UUID, ref: str = "", db: AsyncSession = Depends(get_db)):
    return _landing(await _get(db, NewsShow, show_id), ref)


@public_router.post("/p/{show_id}", response_class=HTMLResponse)
async def sign_up(show_id: uuid.UUID, email: str = Form("", max_length=254),
                  consent: str = Form(""), ref: str = Form("", max_length=16),
                  db: AsyncSession = Depends(get_db)):
    show = await _get(db, NewsShow, show_id)
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+", email):
        return _landing(show, ref, "Please enter a valid email address.", 422)
    if consent != "yes":
        return _landing(show, ref, "Please tick the box so we may email you.", 422)
    try:
        async with db.begin_nested():
            db.add(NewsLead(show_id=show.id, email=email, consent=True,
                            source_code=ref or None))
        if ref:
            await db.execute(update(NewsLink).where(NewsLink.code == ref)
                             .values(signups=NewsLink.signups + 1))
    except IntegrityError:
        pass    # already signed up: same answer, so nobody can probe addresses
    await db.commit()
    return _landing(show, "", "Thank you! You are on the list.")
