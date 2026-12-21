"""Strict YouTuber / Creator Name Filter for Topics, Titles, Descriptions & Scripts.

Ensures Lapemint NEVER generates Minecraft Shorts topics, titles, hooks, descriptions,
or scripts naming real-world YouTubers or creators (e.g., Techno Gamerz, Mythpat,
Anshu Bisht, GamerFleet, Dream, MrBeast, etc.). Fictional in-game Minecraft lore
characters (Herobrine, Steve, Alex, Entity 303, Warden, Enderman, etc.) remain allowed.
"""
from __future__ import annotations

import re
from typing import Any

NO_YOUTUBER_PROMPT_RULE = (
    "\nSTRICT ZERO-YOUTUBER-NAME RULE (MANDATORY):\n"
    "- NEVER mention, reference, or name ANY real-world YouTuber, streamer, or content creator "
    "in any topic, title, hook, description, tag, or script line!\n"
    "- Strictly banned examples (and ALL others like them): Techno Gamerz, Ujjwal, Mythpat, "
    "Anshu Bisht, GamerFleet, SmartyPie, YesSmartyPie, Himlands, Chapati Hindustani Gamer, "
    "Live Insaan, Triggered Insaan, BeastBoyShub, Total Gaming, Ajju Bhai, CarryMinati, ProBoiz, "
    "Dream, Technoblade, MrBeast, PewDiePie, Camman18, Mumbo Jumbo, Grian, TommyInnit, etc.\n"
    "- Keep every topic 100% focused on MINECRAFT itself: mobs, bosses, structures, biomes, seeds, "
    "glitches, secret mechanics, lore, and experiments (fictional lore like Herobrine/Steve/Alex IS allowed).\n"
)

# Canonical banned creator names & common spellings/handles (normalized lowercase alphanumeric)
_BANNED_CREATOR_PHRASES: tuple[str, ...] = (
    # Indian Minecraft & Gaming creators
    "techno gamerz", "technogamerz", "techno gamer", "technogamer", "ujjwal gamer", "ujjwal chaurasia", "ujjwal",
    "mythpat", "mithpat", "myth pat", "mithilesh patankar",
    "anshu bisht", "anshubisht", "anshu bhist", "anshubhist", "anshu yt",
    "gamerfleet", "gamer fleet", "notgamerfleet", "anshu bisht yt",
    "yessmartypie", "yes smartypie", "smartypie", "smarty pie",
    "himlands", "hogalalla", "wizord", "ezio18rip", "senpaispider", "senpai spider",
    "chapatihindustani", "chapati hindustani", "chapati gamer", "loggy gamer", "loggy",
    "live insaan", "liveinsaan", "triggered insaan", "triggeredinsaan", "fukra insaan", "fukrainsaan", "nischay malhan",
    "beastboyshub", "beast boy shub", "shubham saini",
    "total gaming", "totalgaming", "ajju bhai", "ajjubhai",
    "desi gamers", "desigamers", "amit bhai", "gyan gaming", "lokesh gamer", "badge 99", "badge99",
    "two side gamers", "as gaming", "raistar", "tonde gamer", "sk sabir",
    "proboiz", "proboiz95", "pro boiz", "bixu", "andreobee", "ron gaming", "blackclue", "black clue",
    "carryminati", "carry minati", "carryislive", "rawknee", "slayypoint", "slayy point",
    "khatarnak onespot", "khatarnak oneshot", "onespot gaming",
    "payal gaming", "dynamo gaming", "mortal", "jonathan gaming", "scout op", "sc0ut",
    "mc addon", "catkincraft", "catkin craft", "fleet kingdom", "anant", "chaitanya",
    "ayush more", "aayu and pihu", "sourav joshi", "elvish yadav", "mr indian hacker", "crazy xyz",
    "tmkoc", "dakshin", "niro gamer", "spunky insaan", "herobrine smp", "lapatasmp", "lapata smp",
    "stevee", "bebu", "yelloool", "yelloool yt", "senpai", "loyalsmp", "loyal smp", "headsteal",
    "fleet smp", "bulky star", "bulkystar", "gamerfleet smp", "nischay", "ujju",
    # Global Minecraft & Gaming creators
    "mrbeast", "mr beast", "jimmy donaldson",
    "pewdiepie", "pew die pie",
    "dream smp", "dreamsmp", "technoblade", "techno blade",
    "tommyinnit", "tommy innit", "tubbo", "ranboo", "wilbur soot", "philza", "ph1lza",
    "skeppy", "badboyhalo", "bad boy halo", "georgenotfound", "sapnap", "quackity", "karl jacobs",
    "fundy", "purpled", "clownpierce", "rekrap", "parrot", "spokeishere",
    "camman18", "camman", "skip the tutorial", "phoenix sc", "phoenixsc", "magmamusen",
    "ibxtoycat", "antvenom", "captainsparklez", "bajan canadian", "jeromeasf",
    "dantdm", "popularmmos", "prestonplayz", "preston plays", "unspeakable", "ssundee",
    "stampy", "stampylongnose", "stampylonghead",
    "mumbo jumbo", "mumbojumbo", "grian", "iskall", "goodtimeswithscar", "ethoslab",
    "hermitcraft", "ldshadowlady", "smallishbeans", "aphmau", "itsfunneh", "kreekcraft",
    "ishowspeed", "i show speed", "kai cenat", "kaicenat", "markiplier", "jacksepticeye",
    "lazarbeam", "ali a", "lachlan", "sidemen", "logan paul", "jake paul", "xqc", "shroud", "ninja",
)

# Short standalone creator handles/abbreviations matched with strict word boundaries
_BANNED_SHORT_TOKENS: tuple[str, ...] = (
    "bbs", "tsg", "dream", "carry", "ujjwal", "mythpat", "mithpat",
    "anshubisht", "anshubhist", "smartypie", "gamerfleet", "proboiz",
    "chapati", "mrbeast", "pewdiepie", "technoblade", "camman18",
)

# Compile normalized regex patterns once
_NORMALIZED_PHRASES: list[tuple[str, re.Pattern[str]]] = []
for phrase in sorted(set(_BANNED_CREATOR_PHRASES), key=len, reverse=True):
    clean = re.sub(r"[^a-z0-9]+", r"[\\s_\\-]*", phrase.strip().lower())
    pat = re.compile(rf"(?<![a-z0-9]){clean}(?![a-z0-9])", re.IGNORECASE)
    _NORMALIZED_PHRASES.append((phrase, pat))

_SHORT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (tok, re.compile(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", re.IGNORECASE))
    for tok in _BANNED_SHORT_TOKENS
]

# Also catch squashed forms like "@AnshuBishtYT" or "#technogamerz"
_SQUASHED_CREATORS: tuple[str, ...] = tuple(
    sorted(
        {
            re.sub(r"[^a-z0-9]", "", p.lower())
            for p in _BANNED_CREATOR_PHRASES
            if len(re.sub(r"[^a-z0-9]", "", p.lower())) >= 7
        },
        key=len,
        reverse=True,
    )
)


def contains_youtuber_name(text: str) -> str | None:
    """Return matched banned YouTuber/creator name if found in `text`, else None."""
    if not text or not str(text).strip():
        return None
    s = str(text).lower()
    # Skip harmless "dream" ONLY when used clearly as English phrase? No — user explicitly said "NO youtubers name, no one".
    for phrase, pat in _NORMALIZED_PHRASES:
        if pat.search(s):
            return phrase
    for tok, pat in _SHORT_PATTERNS:
        if pat.search(s):
            return tok
    squashed = re.sub(r"[^a-z0-9]", "", s)
    for sq in _SQUASHED_CREATORS:
        if sq in squashed:
            return sq
    return None


def filter_topics_no_youtubers(topics: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep only topic dicts free of real-world YouTuber/creator names.

    Returns (clean_topics, rejected_reasons).
    """
    clean: list[dict[str, Any]] = []
    rejected: list[str] = []
    for t in topics or []:
        hay = " ".join(
            str(t.get(k) or "")
            for k in ("title_hindi", "topic_core", "hook_angle", "why_viral")
        )
        hit = contains_youtuber_name(hay)
        if hit:
            rejected.append(f"{str(t.get('title_hindi') or t.get('topic_core') or '')[:50]} (banned creator: {hit})")
            continue
        clean.append(t)
    return clean, rejected


def sanitize_reference_titles(titles: list[str]) -> list[str]:
    """Drop reference titles containing YouTuber names so Nova doesn't mimic them."""
    return [t for t in titles if not contains_youtuber_name(str(t or ""))]
