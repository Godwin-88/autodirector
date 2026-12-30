"""Per-country settings. Adding a country means adding an entry here."""
from dataclasses import dataclass, field
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    news_language: str               # Google News "hl" value
    x_woeid: int                     # X (Twitter) trends location
    news_queries: Tuple[str, ...]
    # Words that carry no topic information in this country's headlines
    stopwords: Tuple[str, ...] = ()
    extra_feeds: Tuple[Tuple[str, str], ...] = ()   # (source name, RSS url)
    voices: List[Dict[str, str]] = field(default_factory=list)


COUNTRIES: Dict[str, Country] = {
    "KE": Country(
        code="KE",
        name="Kenya",
        news_language="en-KE",
        x_woeid=23424863,
        news_queries=(
            "Kenya politics when:2d",
            "Kenya parliament OR senate when:2d",
            "Kenya 2027 election IEBC when:2d",
            "Kenya tax OR budget OR \"Finance Bill\" when:2d",
        ),
        stopwords=("kenya", "kenyan", "kenyans", "nairobi", "2027"),
        extra_feeds=(
            ("The Standard", "https://www.standardmedia.co.ke/rss/politics.php"),
        ),
        voices=[
            {"id": "en-KE-ChilembaNeural", "label": "Kenyan English, male"},
            {"id": "en-KE-AsiliaNeural", "label": "Kenyan English, female"},
            {"id": "sw-KE-RafikiNeural", "label": "Kenyan Swahili, male"},
            {"id": "sw-KE-ZuriNeural", "label": "Kenyan Swahili, female"},
            {"id": "en-TZ-ElimuNeural", "label": "Tanzanian English, male"},
            {"id": "en-TZ-ImaniNeural", "label": "Tanzanian English, female"},
            {"id": "en-NG-AbeoNeural", "label": "Nigerian English, male"},
            {"id": "en-NG-EzinneNeural", "label": "Nigerian English, female"},
        ],
    ),
}


def get_country(code: str) -> Country:
    try:
        return COUNTRIES[code.upper()]
    except KeyError:
        raise ValueError(f"Country '{code}' is not set up yet")
