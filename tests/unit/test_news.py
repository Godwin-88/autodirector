"""Baby news: rules, trends, script writing, rendering and API."""
import io
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import services.news.media as media
from api.routes import news as api
from core.config import get_settings
from core.database import Base, get_db
from models.news import NewsCharacter, NewsEpisode, NewsShot, NewsShow, NewsTopic
from services.news import pipeline, render
from services.news.countries import get_country
from services.news.rules import balance_warning, billed_secs, check_script, topic_block_reason
from services.news.script_writer import ScriptWriter
from services.news.trends import TrendFinder, parse_feed

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
CAMPS = {"Baby Boss": "Government", "Baby Rival": "Opposition", "Baby Citizen": ""}
SCRIPT = {
    "title": "The Biscuit Tax", "post_text": "Sharing is hard.",
    "hashtags": ["#BabyNews", "Kenya"],
    "shots": [
        {"speaker": "baby boss", "line": "I need one bite of your biscuit.", "action": "points at biscuit"},
        {"speaker": "Baby Citizen", "line": "You had a bite yesterday."},
        {"speaker": "Baby Boss", "line": "That was the biscuit bite. This is the chewing bite."},
        {"speaker": "Baby Rival", "line": "When I am boss, I will take smaller bites!"},
    ] * 3,
}
REVIEW = {"teased": {"Baby Boss": 3, "Baby Rival": 1}, "problems": []}


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    async def complete_json(self, model, messages, temperature=0.3):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.loads(json.dumps(reply))


async def fake_voice(text, voice, rate, pitch, output):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=1.1", str(output)], check=True)


@pytest_asyncio.fixture
async def sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "ROOT", tmp_path / "output")
    # Never let a developer's real keys leak into the tests
    for name in ("admin_api_key", "wan_api_key", "b2_key_id", "youtube_api_key", "x_bearer_token"):
        monkeypatch.setattr(get_settings(), name, "")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    tables = [t for n, t in Base.metadata.tables.items() if n.startswith("news_")]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def make_episode(sessions, status="writing", shots=()):
    async with sessions() as db:
        show = NewsShow(name="Baby News", characters=[
            NewsCharacter(name=n, camp=c) for n, c in CAMPS.items()])
        episode = NewsEpisode(show=show, topic="Biscuit levy", facts="A levy was proposed.",
                              status=status, shots=list(shots))
        db.add(episode)
        await db.commit()
        return str(episode.id)


async def load(sessions, episode_id):
    async with sessions() as db:
        return await pipeline._load(db, episode_id)


# ── Rules ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,blocked", [
    ("Two killed in Nairobi protest", True),
    ("MPs mourn colleague at funeral", True),
    ("Al-Shabaab attack in Garissa", True),
    ("Watu wawili wameuawa", True),
    ("Remembering the running icons we lost in 2026", True),
    ("Party lost the by-election", False),
    ("Senate debates new housing levy", False),
    ("Party leaders to skip coalition award dinner", False),
    ("Warning over budget deadline", False),     # "war" only as a whole word
])
def test_topic_rules(text, blocked):
    assert bool(topic_block_reason([text])) is blocked


def test_script_rules():
    shots = [{"speaker": "Baby Boss", "line": "You stupid biscuit", "action": ""},
             {"speaker": "Stranger", "line": "word " * 40, "action": "waves a gun"}]
    text = " | ".join(i["message"] for i in check_script(shots, CAMPS, {})
                      if i["severity"] == "block")
    for expected in ("cursing", "not in the cast", "too long", "violence"):
        assert expected in text


def test_fairness():
    shots = [{"speaker": s, "line": "word " * 20, "action": ""}
             for s in ("Baby Boss", "Baby Rival", "Baby Citizen", "Baby Boss", "Baby Rival")]
    assert [i["message"] for i in check_script(shots, CAMPS, {"Government": 4})] == [
        "One-sided: nobody teases Opposition"]
    assert check_script(shots, CAMPS, {"Government": 4, "Opposition": 1}) == []
    assert "Government" in balance_warning({"Government": 18, "Opposition": 2})
    assert balance_warning({"Government": 11, "Opposition": 9}) is None
    assert balance_warning({"Government": 3, "Opposition": 0}) is None   # too few to judge


# ── Trends ───────────────────────────────────────────────────────────────

def feed(*items):
    date = format_datetime(datetime.now(timezone.utc) - timedelta(hours=2))
    return ("<rss><channel>" + "".join(
        f"<item><title>{t} - {s}</title><link>https://x.test/{n}</link>"
        f"<source url='https://x.test'>{s}</source><pubDate>{date}</pubDate></item>"
        for n, (t, s) in enumerate(items)) + "</channel></rss>").encode()


NEWS = feed(
    ("Finance Bill proposes new bread levy", "Nation"),
    ("Outrage as Finance Bill bread levy tabled", "The Star"),
    ("MPs split over bread levy in Finance Bill", "Citizen"),
    ("Governor opens cattle dip in Narok", "Nation"),
    ("Three killed as lorry overturns on highway", "Nation"),
    ("Lorry overturns on highway, three killed", "The Star"),
)


@pytest.mark.asyncio
async def test_trend_finder_groups_ranks_and_survives_failures():
    def respond(request):
        if request.url.host == "news.google.com":
            return httpx.Response(200, content=NEWS)
        if request.url.host == "trends.google.com":
            return httpx.Response(200, content=feed(("bread levy", "Google Trends")))
        return httpx.Response(500)

    report = await TrendFinder(httpx.MockTransport(respond)).find(get_country("KE"), [])
    top = report.topics[0]
    assert "levy" in top.title and top.source_count == 3
    assert top.trending_on == ["google"] and top.blocked_reason is None
    assert report.topics[-1].blocked_reason.startswith("death")
    assert report.sources["The Standard"] == "failed: HTTP 500"
    assert report.sources["X"].startswith("skipped")


def test_feed_rejects_entities_and_unsafe_links():
    with pytest.raises(ValueError):
        parse_feed(b'<!DOCTYPE r [<!ENTITY a "b">]><rss/>', "x")
    assert parse_feed(b"<rss><item><title>t</title><link>javascript:1</link></item></rss>", "x") == []


# ── Script writer ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_write_script_repairs_then_saves(sessions):
    episode_id = await make_episode(sessions)
    bad = {**SCRIPT, "shots": [{**SCRIPT["shots"][0], "line": "You idiot"}] + SCRIPT["shots"][1:]}
    llm = FakeLLM(bad, SCRIPT, REVIEW)
    await pipeline.write_script(sessions, episode_id, ScriptWriter(llm))
    episode = await load(sessions, episode_id)
    assert episode.status == "review" and len(episode.shots) == 12
    assert episode.shots[0].speaker == "Baby Boss"          # name fixed to the cast's spelling
    assert episode.hashtags == ["BabyNews", "Kenya"]
    assert episode.teased == {"Government": 3, "Opposition": 1} and episode.issues == []
    assert "cursing" in llm.calls[1][-1]["content"]


@pytest.mark.asyncio
async def test_failed_review_is_reported_not_hidden(sessions):
    episode_id = await make_episode(sessions)
    await pipeline.write_script(
        sessions, episode_id, ScriptWriter(FakeLLM(SCRIPT, RuntimeError("down"))))
    messages = [i["message"] for i in (await load(sessions, episode_id)).issues]
    assert any("review did not run" in m for m in messages)


@pytest.mark.asyncio
async def test_script_failure_marks_episode(sessions):
    episode_id = await make_episode(sessions)
    await pipeline.write_script(
        sessions, episode_id, ScriptWriter(FakeLLM(RuntimeError("no key"))))
    episode = await load(sessions, episode_id)
    assert episode.status == "failed" and "no key" in episode.error


# ── Rendering ────────────────────────────────────────────────────────────

def two_shots():
    return [NewsShot(position=1, speaker="Baby Boss", line="One bite {of} your biscuit please."),
            NewsShot(position=2, speaker="Baby Citizen", line="No!")]


@needs_ffmpeg
@pytest.mark.asyncio
async def test_preview_render_makes_vertical_video(sessions):
    episode_id = await make_episode(sessions, "rendering", two_shots())
    await pipeline.render_episode(sessions, episode_id, "preview", speaker=fake_voice)
    episode = await load(sessions, episode_id)
    assert (episode.status, episode.error) == ("done", None)
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,duration",
         "-of", "json", str(media.ROOT / episode.preview_key)], capture_output=True, check=True)
    video, audio = json.loads(out.stdout)["streams"]
    assert (video["width"], video["height"], audio["codec_name"]) == (1080, 1920, "aac")
    assert float(video["duration"]) == pytest.approx(4.0, abs=0.1)
    assert float(audio["duration"]) == pytest.approx(float(video["duration"]), abs=0.1)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_paid_render_retries_only_failed_shots(sessions, tmp_path):
    episode_id = await make_episode(sessions, "rendering", two_shots())
    async with sessions() as db:
        for c in (await pipeline._load(db, episode_id)).show.characters:
            c.image_key = f"{c.name}.png"
        await db.commit()

    class FakeWan:
        fail, calls = True, []

        async def generate_talking_shot(self, **kw):
            self.calls.append(kw)
            if self.fail and "Citizen" in kw["image_url"]:
                raise RuntimeError("quota")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc=s=720x1280:d=1:r=24", kw["output_path"]], check=True)

    store = media.MediaStore()
    store.public_url = lambda key: f"https://b2.test/{key}"
    wan = FakeWan()
    args = dict(store=store, speaker=fake_voice, provider=wan)
    await pipeline.render_episode(sessions, episode_id, "wan", **args)
    episode = await load(sessions, episode_id)
    assert episode.status == "failed" and "2" in episode.error
    assert episode.shots[0].wan_key and episode.shots[1].error == "quota"

    wan.fail, wan.calls = False, []
    await pipeline.render_episode(sessions, episode_id, "wan", **args)
    episode = await load(sessions, episode_id)
    assert episode.status == "done" and episode.final_key and len(wan.calls) == 1
    call = wan.calls[0]
    assert call["duration_secs"] == 2 and "never photorealistic" in call["prompt"]


def test_paid_estimate_rounds_every_shot_up():
    assert billed_secs(["No!", "word " * 10]) == 2 + 5


@pytest.mark.asyncio
async def test_wan_talking_shot_request(tmp_path):
    from services.generation.providers.wan import WanProvider
    sent = []

    def respond(request):
        if request.method == "POST":
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"output": {"task_id": "t1"}})
        if request.url.path.endswith("/tasks/t1"):
            return httpx.Response(200, json={"output": {
                "task_status": "SUCCEEDED", "video_url": "https://cdn.test/v.mp4"}})
        return httpx.Response(200, content=b"clip")

    real = httpx.AsyncClient
    with patch("services.generation.providers.wan.httpx.AsyncClient",
               lambda **kw: real(transport=httpx.MockTransport(respond))):
        path = await WanProvider().generate_talking_shot(
            "https://b2.test/i.png", "https://b2.test/v.wav", "p", "n",
            str(tmp_path / "o.mp4"), 4)
    assert path.read_bytes() == b"clip"
    assert [m["type"] for m in sent[0]["input"]["media"]] == ["first_frame", "driving_audio"]
    assert sent[0]["parameters"]["duration"] == 4


def test_captions_cannot_inject_styling():
    ass = render.build_captions([("{\\b1}hello there my friend again", 3.0)])
    assert "{" not in ass and "\\" not in ass
    assert render.LABEL in ass


# ── API ──────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def client(sessions):
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/news")
    app.include_router(api.public_router, prefix="/api/v1/news")

    async def db():
        async with sessions() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = db
    tasks = MagicMock()
    with patch.dict("sys.modules", {"workers.news_tasks": tasks}):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1/news",
        ) as c:
            c.tasks = tasks
            yield c


@pytest.mark.asyncio
async def test_api_topic_to_episode(client, sessions):
    show = (await client.post("/shows", json={"name": "Baby News"})).json()
    async with sessions() as db:
        good = NewsTopic(country="KE", title="Bread levy", source_count=2,
                         articles=[{"title": "Bread levy tabled", "source": "Nation"}])
        thin = NewsTopic(country="KE", title="Rumour", source_count=1)
        db.add_all([good, thin])
        await db.commit()
    url = f"/shows/{show['id']}/episodes"
    assert (await client.post(url, json={"topic_id": str(good.id)})).status_code == 422  # no cast
    for name in ("Baby Boss", "Baby Rival"):
        assert (await client.post(f"/shows/{show['id']}/characters", json={"name": name})).status_code == 201
    assert (await client.post(f"/shows/{show['id']}/characters", json={"name": "Baby Boss"})).status_code == 409
    assert (await client.post(url, json={"topic_id": str(thin.id)})).status_code == 422
    assert (await client.post(url, json={"topic": "Clash", "facts": "Two killed"})).status_code == 422
    created = await client.post(url, json={"topic_id": str(good.id)})
    assert created.status_code == 201
    client.tasks.write_script.delay.assert_called_once_with(created.json()["id"])
    episode = (await client.get(f"/episodes/{created.json()['id']}")).json()
    assert "Bread levy tabled (Nation)" in episode["facts"] and len(episode["links"]) == 4


@pytest.mark.asyncio
async def test_api_review_edit_and_approve(client, sessions):
    episode_id = await make_episode(sessions, "review", two_shots())
    base = f"/episodes/{episode_id}"
    shot = (await client.get(base)).json()["shots"][0]
    body = {k: shot[k] for k in ("speaker", "line", "action", "camera")}
    edited = await client.put(f"{base}/shots/{shot['id']}", json={**body, "line": "You idiot"})
    assert any(i["severity"] == "block" for i in edited.json()["issues"])
    assert (await client.post(f"{base}/approve", json={})).status_code == 422
    await client.put(f"{base}/shots/{shot['id']}", json=body)
    blocked = await client.post(f"{base}/approve", json={"provider": "wan"})
    assert blocked.status_code == 422 and "WAN_API_KEY" in blocked.text and "No picture" in blocked.text
    assert (await client.post(f"{base}/approve", json={})).status_code == 202
    assert (await client.post(f"{base}/approve", json={})).status_code == 409   # double click
    client.tasks.render_episode.delay.assert_called_once_with(episode_id, "preview")
    assert (await client.put(f"{base}/shots/{shot['id']}", json=body)).status_code == 409


@pytest.mark.asyncio
async def test_api_picture_upload(client, sessions):
    show = (await client.post("/shows", json={"name": "S"})).json()
    char = (await client.post(f"/shows/{show['id']}/characters", json={"name": "Baby"})).json()
    url = f"/characters/{char['id']}/image"
    buf = io.BytesIO()
    Image.new("RGB", (720, 1280)).save(buf, "PNG")
    good = {"file": ("a.png", buf.getvalue())}
    assert (await client.post(url, files=good)).status_code == 422               # not confirmed
    yes = {"is_cartoon": "true"}
    assert (await client.post(url, files={"file": ("a.png", b"no")}, data=yes)).status_code == 422
    assert (await client.post(url, files=good, data=yes)).json()["has_image"]
    assert (await client.get(url)).headers["content-type"] == "image/png"


@pytest.mark.asyncio
async def test_links_landing_page_and_signups(client, sessions):
    bad = await client.post("/shows", json={"name": "S", "destination_url": "javascript:alert(1)"})
    assert bad.status_code == 422
    show = (await client.post("/shows", json={"name": "<b>S</b>"})).json()
    for n in "ab":
        await client.post(f"/shows/{show['id']}/characters", json={"name": n})
    ep = (await client.post(f"/shows/{show['id']}/episodes", json={"topic": "t", "facts": "f"})).json()
    link = (await client.get(f"/episodes/{ep['id']}")).json()["links"][0]
    code = link["url"].rsplit("/", 1)[1]
    hop = await client.get(f"/go/{code}")
    assert hop.status_code == 302 and hop.headers["location"].endswith(f"/p/{show['id']}?ref={code}")
    page = await client.get(f"/p/{show['id']}?ref={code}")
    assert "<b>S</b>" not in page.text and "&lt;b&gt;" in page.text and code in page.text
    form = {"email": "Fan@Example.com", "ref": code}
    assert (await client.post(f"/p/{show['id']}", data=form)).status_code == 422  # no consent
    for _ in range(2):
        assert (await client.post(f"/p/{show['id']}", data={**form, "consent": "yes"})).status_code == 200
    link = (await client.get(f"/episodes/{ep['id']}")).json()["links"][0]
    assert (link["clicks"], link["signups"]) == (1, 1)
    # Sign-ups are personal data: locked until an admin key exists, then need it
    leads = f"/shows/{show['id']}/leads.csv"
    assert (await client.get(leads)).status_code == 403
    with patch.object(api, "get_settings") as settings:
        settings.return_value.admin_api_key = "s3cret"
        assert (await client.get(leads)).status_code == 401
        assert (await client.get("/shows")).status_code == 401
        ok = await client.get(leads, headers={"X-Admin-Key": "s3cret"})
        gone = {"headers": {"X-Admin-Key": "s3cret"}}
        await client.delete(leads[:-4], params={"email": "FAN@example.com"}, **gone)
        assert "fan@example.com" not in (await client.get(leads, **gone)).text
    assert "fan@example.com" in ok.text
