"""Trend finder: what is trending, backed by what the news reports.

News feeds supply the facts and form the topics. Search and social trends only
raise a topic's rank, because a bare keyword is not enough to joke about.
"""
import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Set
from urllib.parse import quote_plus
from xml.etree import ElementTree

import httpx

from core.config import get_settings
from core.logging import get_logger
from services.news.countries import Country
from services.news.rules import topic_block_reason

logger = get_logger("news.trends")

MIN_SOURCES = 2
MAX_TOPICS = 40
_MAX_FEED_BYTES = 5_000_000
_STOPWORDS = set(
    "a about after all amid an and are as at be been but by can could day for "
    "from full had has have he her him his how in inside into is it its just "
    "know list may more new news no not now of off on one or out over says say "
    "said she should so than that the their them they this three to today two "
    "under up video was we what when where which who why will with you your "
    "live latest year week why during before against ahead every also must "
    "ya wa na kwa ni la za katika".split()
)


@dataclass
class Article:
    title: str
    source: str
    url: str
    published_at: Optional[datetime]
    words: Set[str] = field(default_factory=set)


@dataclass
class Topic:
    title: str
    keywords: List[str]
    articles: List[Article]
    trending_on: List[str]
    score: float
    blocked_reason: Optional[str]

    @property
    def source_count(self) -> int:
        return len({a.source.lower() for a in self.articles})


@dataclass
class TrendReport:
    topics: List[Topic]
    # source name -> "ok (12)" | "skipped: no key" | "failed: ..."
    sources: Dict[str, str]


def _words(text: str, ignore: Set[str]) -> Set[str]:
    found = set()
    for word in re.findall(r"[a-z0-9]+", re.sub(r"['’]s\b", "", text.lower())):
        if len(word) > 2 and word not in _STOPWORDS and word not in ignore:
            # Light plural folding so "taxes"/"tax" style variants meet
            if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
                word = word[:-1]
            found.add(word)
    return found


def parse_feed(xml: bytes, default_source: str) -> List[Article]:
    """Parse an RSS 2.0 feed (Google News puts the outlet in <source>)."""
    if b"<!ENTITY" in xml:
        raise ValueError("feed declares XML entities")
    articles = []
    for item in ElementTree.fromstring(xml).iter("item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        if not title or not url.startswith(("http://", "https://")):
            continue
        source = (item.findtext("source") or default_source).strip()
        suffix = f" - {source}"
        if title.endswith(suffix):
            title = title[: -len(suffix)]
        published = None
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
        articles.append(Article(title, source, url, published))
    return articles


def group_articles(articles: List[Article], ignore: Set[str]) -> List[List[Article]]:
    """Group headlines about the same story by shared distinctive words."""
    seen, unique = set(), []
    for article in articles:
        key = (article.source.lower(), article.title.lower())
        if key not in seen:
            seen.add(key)
            article.words = _words(article.title, ignore)
            unique.append(article)

    frequency: Dict[str, int] = {}
    for article in unique:
        for word in article.words:
            frequency[word] = frequency.get(word, 0) + 1
    # Words in a large share of headlines ("president") do not identify a story
    common = max(6, len(unique) * 0.15)

    groups: List[List[Article]] = []
    for article in unique:
        distinct = {w for w in article.words if frequency[w] <= common}
        best, best_score = None, 0.0
        for group in groups:
            for position, other in enumerate(group):
                theirs = {w for w in other.words if frequency[w] <= common}
                shared = len(distinct & theirs)
                # Later members need a stronger match, so groups do not drift
                if shared < (2 if position == 0 else 3):
                    continue
                score = shared / min(len(distinct), len(theirs))
                if score >= 0.34 and score > best_score:
                    best, best_score = group, score
        if best is None:
            groups.append([article])
        else:
            best.append(article)
    return groups


def rank_topics(articles: List[Article], trends: Dict[str, List[str]],
                country: Country, names: List[str],
                now: Optional[datetime] = None) -> List[Topic]:
    """Build ranked topics from articles and per-platform trend phrases."""
    now = now or datetime.now(timezone.utc)
    ignore = set(country.stopwords)
    recent = [a for a in articles
              if a.published_at is None or now - a.published_at < timedelta(days=4)]
    name_words = [w for w in (_words(n, ignore) for n in names) if w]

    topics = []
    for group in group_articles(recent, ignore):
        counts: Dict[str, int] = {}
        for article in group:
            for word in article.words:
                counts[word] = counts.get(word, 0) + 1
        keywords = sorted(counts, key=lambda w: (-counts[w], w))[:8]
        text = set(counts)

        trending_on = sorted(
            platform for platform, phrases in trends.items()
            if any((p := _words(phrase, ignore)) and p <= text for phrase in phrases)
        )
        dates = [a.published_at for a in group if a.published_at]
        age_hours = (now - max(dates)).total_seconds() / 3600 if dates else 48
        sources = len({a.source.lower() for a in group})
        score = (
            min(sources, 8) * 10
            + len(trending_on) * 15
            + max(0.0, 24 - age_hours) * 0.5
            + (15 if any(n <= text for n in name_words) else 0)
        )
        topics.append(Topic(
            title=group[0].title,
            keywords=keywords,
            articles=group[:12],
            trending_on=trending_on,
            score=round(score, 1),
            blocked_reason=topic_block_reason([a.title for a in group]),
        ))
    topics.sort(key=lambda t: (t.blocked_reason is not None, -t.score))
    return topics[:MAX_TOPICS]


class TrendFinder:
    """Fetches every source; one failing source never stops the others."""

    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.settings = get_settings()
        self._transport = transport

    async def find(self, country: Country, names: List[str]) -> TrendReport:
        status: Dict[str, str] = {}
        async with httpx.AsyncClient(
            timeout=20, follow_redirects=True, transport=self._transport,
            headers={"User-Agent": "Mozilla/5.0 (compatible; trend-reader/1.0)"},
        ) as client:
            feeds = [
                (f"Google News: {q}", "Google News",
                 "https://news.google.com/rss/search?q=" + quote_plus(q)
                 + f"&hl={country.news_language}&gl={country.code}"
                 + f"&ceid={country.code}:en")
                for q in country.news_queries
            ] + [(name, name, url) for name, url in country.extra_feeds]

            async def run(label, call):
                try:
                    result = await call
                    status[label] = f"ok ({len(result)})"
                    return result
                except Exception as e:
                    logger.warning("trend_source_failed", source=label, error=str(e))
                    reason = (f"HTTP {e.response.status_code}"
                              if isinstance(e, httpx.HTTPStatusError)
                              else type(e).__name__)
                    status[label] = f"failed: {reason}"
                    return []

            async def feed(source, url):
                return parse_feed(await self._get(client, url), source)

            social = {"google": ("Google Trends", self._google(client, country))}
            if self.settings.youtube_api_key:
                social["youtube"] = ("YouTube", self._youtube(client, country))
            else:
                status["YouTube"] = "skipped: no YOUTUBE_API_KEY"
            if self.settings.x_bearer_token:
                social["x"] = ("X", self._x(client, country))
            else:
                status["X"] = "skipped: no X_BEARER_TOKEN"

            news = await asyncio.gather(*(run(l, feed(s, u)) for l, s, u in feeds))
            phrases = await asyncio.gather(*(run(l, c) for l, c in social.values()))

        articles = [a for batch in news for a in batch]
        trends = dict(zip(social, phrases))
        return TrendReport(rank_topics(articles, trends, country, names), status)

    async def _get(self, client, url, **kwargs) -> bytes:
        response = await client.get(url, **kwargs)
        response.raise_for_status()
        if len(response.content) > _MAX_FEED_BYTES:
            raise ValueError("response too large")
        return response.content

    async def _google(self, client, country) -> List[str]:
        xml = await self._get(
            client, f"https://trends.google.com/trending/rss?geo={country.code}")
        return [a.title for a in parse_feed(xml, "Google Trends")]

    async def _youtube(self, client, country) -> List[str]:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "snippet", "chart": "mostPopular", "maxResults": 50,
                    "regionCode": country.code, "videoCategoryId": "25"},
            headers={"X-Goog-Api-Key": self.settings.youtube_api_key},
        )
        response.raise_for_status()
        phrases = []
        for item in response.json().get("items", []):
            # Tags are short phrases, which match headlines better than titles
            phrases += item["snippet"].get("tags", [])[:15]
        return phrases

    async def _x(self, client, country) -> List[str]:
        response = await client.get(
            f"https://api.x.com/2/trends/by/woeid/{country.x_woeid}",
            headers={"Authorization": f"Bearer {self.settings.x_bearer_token}"},
        )
        response.raise_for_status()
        return [
            # "#FinanceBill2026" -> "Finance Bill 2026"
            re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", t["trend_name"].lstrip("#"))
            for t in response.json().get("data", [])
        ]
