"""Content rules for the baby news show.

The show is innocent and even-handed: no cursing, killing, war, ethnic or
religious jokes. These word checks are a first net; the AI review in
``script_writer`` and the human approval step come after it.
"""
import math
import re
from typing import Dict, List, Optional

MIN_SECS = 30
MAX_SECS = 120
MAX_WORDS_PER_LINE = 28          # about 11 seconds; Wan clips stop at 15
WORDS_PER_SEC = 2.5
SHOT_PADDING_SECS = 0.35

_RULES = {
    "death or killing": (
        r"kill\w*|dead|death\w*|die[sd]?|dying|murder\w*|massacre\w*|"
        r"assassinat\w*|funeral\w*|buri(?:al|ed)\w*|corpse\w*|coffin\w*|"
        r"obituar\w*|passed away|(?:we|we've|we have) lost|rest in peace|"
        r"suicide\w*|fatal\w*|execut(?:ed|ion|ions)|mourn\w*|"
        r"kifo|vifo|kuua|ameuawa|wameuawa|mauaji|mazishi|maiti"
    ),
    "violence or war": (
        r"war|wars|warfare|bomb\w*|gun|guns|gunm[ae]n|shoot\w*|shot dead|"
        r"bullet\w*|attack\w*|terror\w*|militia\w*|bandit\w*|shabaab|"
        r"stab\w*|assault\w*|tortur\w*|abduct\w*|kidnap\w*|genocide|weapon\w*|"
        r"vita|bunduki|shambulio|utekaji"
    ),
    "sexual content or abuse": (
        r"rape\w*|sex\w*|defil\w*|molest\w*|porn\w*|nude\w*|ubakaji"
    ),
    "ethnic or religious targeting": (
        r"tribe\w*|tribal\w*|ethnic\w*|madoadoa|kabila|makabila|infidel\w*|kafir\w*"
    ),
    "tragedy": (
        r"crash(?:es|ed)?|disaster\w*|tragedy|tragic|drown\w*|collapsed building|"
        r"landslide\w*|epidemic\w*|cholera|ebola|cancer|hospitali[sz]ed"
    ),
}
_CURSING = (
    r"fuck\w*|shit\w*|bitch\w*|bastard\w*|arsehole\w*|asshole\w*|damn\w*|"
    r"crap|piss\w*|malaya|mavi|matako|mjinga|wajinga|pumbavu|shenzi|idiot\w*|stupid"
)


def _compile(pattern: str) -> re.Pattern:
    return re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)


_TOPIC_PATTERNS = {name: _compile(p) for name, p in _RULES.items()}
_SCRIPT_PATTERNS = {**_TOPIC_PATTERNS, "cursing or insults": _compile(_CURSING)}


def topic_block_reason(texts: List[str]) -> Optional[str]:
    """Why a news topic is off limits, or None when it is fine."""
    for text in texts:
        for name, pattern in _TOPIC_PATTERNS.items():
            match = pattern.search(text)
            if match:
                return f"{name} (\"{match.group(0)}\")"
    return None


def estimate_secs(lines: List[str]) -> float:
    return sum(len(l.split()) / WORDS_PER_SEC + SHOT_PADDING_SECS for l in lines)


def billed_secs(lines: List[str]) -> int:
    """Seconds a paid provider would bill: whole seconds, at least 2 a shot."""
    return sum(max(2, math.ceil(estimate_secs([line]))) for line in lines)


def check_script(shots: List[Dict[str, str]], camps: Dict[str, str],
                 teased: Dict[str, int]) -> List[Dict[str, str]]:
    """Return rule problems. ``block`` must be fixed; ``warn`` is advice.

    Args:
        shots: dicts with ``speaker``, ``line`` and ``action``.
        camps: character name -> political camp ("" for neutral).
        teased: camp -> number of jokes at its expense.
    """
    issues = []

    def add(severity: str, message: str):
        issues.append({"severity": severity, "message": message})

    for number, shot in enumerate(shots, 1):
        if shot["speaker"] not in camps:
            add("block", f"Shot {number}: \"{shot['speaker']}\" is not in the cast")
        words = len(shot["line"].split())
        if words == 0:
            add("block", f"Shot {number}: the line is empty")
        if words > MAX_WORDS_PER_LINE:
            add("block", f"Shot {number}: {words} words is too long for one shot "
                         f"(limit {MAX_WORDS_PER_LINE})")
        for field in ("line", "action"):
            for name, pattern in _SCRIPT_PATTERNS.items():
                match = pattern.search(shot.get(field, ""))
                if match:
                    add("block", f"Shot {number}: {name} (\"{match.group(0)}\")")

    secs = estimate_secs([s["line"] for s in shots])
    if not MIN_SECS <= secs <= MAX_SECS:
        add("warn", f"About {secs:.0f} seconds long; the target is "
                    f"{MIN_SECS} to {MAX_SECS}")

    on_screen = {camps.get(s["speaker"], "") for s in shots} - {""}
    if len(on_screen) > 1:
        for camp in sorted(on_screen):
            if not teased.get(camp):
                add("warn", f"One-sided: nobody teases {camp}")
    return issues


def balance_warning(totals: Dict[str, int]) -> Optional[str]:
    """Warn when one camp takes far more of the jokes across episodes."""
    total = sum(totals.values())
    if len(totals) < 2 or total < 10:
        return None
    camp, count = max(totals.items(), key=lambda kv: kv[1])
    fair_share = 1 / len(totals)
    if count / total > min(0.9, fair_share * 1.5):
        return f"{camp} takes {count / total:.0%} of the jokes so far"
    return None
