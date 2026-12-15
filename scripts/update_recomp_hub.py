#!/usr/bin/env python3
"""
Refreshes Sessionist Direct's shared Recomp Hub feeds:
  - recomp-hub/releases.json   : Latest Mac/iOS GitHub releases for every catalog port
  - recomp-hub/discovered.json : Newly discovered open-source Mac/iOS ports across GitHub,
                                 curated awesome-recomp lists, and PortLibrary (non-Switch),
                                 enriched with human-readable game titles, consoles, and summaries
  - recomp-hub/health.json     : Asset-regex drift report for existing ports.json entries

Runs in GitHub Actions with GITHUB_TOKEN (and optional `models: read` for GitHub Models)
so Sessionist Direct users get instant release updates and clean Discover results over
raw.githubusercontent.com with zero GitHub token or API rate limit.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECOMP_DIR = ROOT / "recomp-hub"
PORTS_JSON = RECOMP_DIR / "ports.json"
REPOS_TXT = RECOMP_DIR / "repos.txt"
REJECTED_JSON = RECOMP_DIR / "rejected.json"
RELEASES_OUT = RECOMP_DIR / "releases.json"
DISCOVERED_OUT = RECOMP_DIR / "discovered.json"
HEALTH_OUT = RECOMP_DIR / "health.json"

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
ENABLE_AI_ENRICH = os.environ.get("ENABLE_AI_ENRICH", "1").strip() != "0"
MODELS_ENDPOINT = "https://models.github.ai/inference/chat/completions"
MODELS_MODEL = os.environ.get("GITHUB_MODELS_MODEL", "openai/gpt-4o-mini").strip()
USER_AGENT = "Sessionist-RecompHub-Indexer/1.2"

VALID_CONSOLES = [
    "Xbox 360", "Xbox", "N64", "GameCube", "Wii U", "Wii",
    "PS4", "PS3", "PS2", "PSP", "PS1",
    "SNES", "GBA", "GBC", "NDS", "Dreamcast", "Saturn", "Arcade", "PC", "Other",
]

QUERIES = [
    "topic:recompilation",
    "topic:static-recompilation",
    "topic:recomp",
    "topic:n64recomp",
    "topic:rexglue",
    "topic:pc-port",
    "topic:decompilation macos",
    "topic:source-port macos",
    "topic:game-port",
    "recomp in:name macos",
    "recompiled in:name",
    '"native port" in:description',
    '"static recompilation" in:description',
    '"macOS port" in:description game',
    '"iOS port" in:description game',
    "decomp port in:description ipa",
]

AWESOME_LISTS = [
    "https://raw.githubusercontent.com/abduznik/awesome-x360-recomps/HEAD/README.md",
    "https://raw.githubusercontent.com/Sebastrion/awesome-unofficial-pc-ports/HEAD/README.md",
]

# Keep public Direct feeds strictly free of Switch/key/personal-only projects.
BLOCKED_RE = re.compile(
    r"nxnative|nx2apple|prod\.keys|title\.keys|skyrecomp|smm2recomp|nintendo\s+switch|\(switch\)|switch\s*2|\bnsp\b|\bxci\b|switch\s+recomp|s2arm|scarletnx|pokopia|donkey\s+kong\s+bananza|tears\s+of\s+the\s+kingdom|breath\s+of\s+the\s+wild|link.?s\s+awakening.*switch|bayonetta\s+3",
    re.IGNORECASE,
)

# Known non-game tools, launchers, emulators, and unrelated apps that match "recomp"/"port".
DEFAULT_BLOCKED_REPOS = {
    "dittobyte/recompia",
    "ly05010419/macnativegames",
    "kokagex/pob2-for-macos",
    "boburning/portcove",
    "sp00nznet/recomp-launcher",
    "wheremyfoodat/panda3ds",
    "rexglue/rexglue-sdk",
    "jhaizhou-ops/s2arm",
    "scarletnx/scarletnx",
    "lucas-blip-png/dkb-pc-recomp",
    "peiikai/lasrecomp",
    "zexyen/witch-time",
    "xfractals/pokopia-native",
    "simon3sarkis/super-odyssey-pc-recomp",
    "portlibrary/isolution",
    "wie-project/ps4recomp",
    "misteralex95/xrecomp",
}

MAC_ASSET_EXTS = (".zip", ".dmg", ".tar.gz", ".tar.xz", ".tgz")
MAC_ASSET_HINT = re.compile(r"(mac|darwin|osx|apple)", re.IGNORECASE)
STRONG_PORT_RE = re.compile(
    r"recomp|decomp|\b(source|pc|native|macos|ios|iphone)[ -]port\b|\bports? of\b|\bported\b|reimplementation|reverse[- ]engineer",
    re.IGNORECASE,
)
TOOL_RE = re.compile(
    r"\b(emulator|sdk|toolkit|library|framework|mod manager|recompiler|decompiler|disassembler|tool for|launcher for|installer for|manager for|path of building)\b",
    re.IGNORECASE,
)
NOT_EMULATOR_RE = re.compile(r"\b(not an|no|without( an)?) emulat", re.IGNORECASE)
PORT_WORD_RE = re.compile(r"\b(port|ports|recompilation|recompiled)\b", re.IGNORECASE)
GH_REPO_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
IGNORED_OWNERS = {"topics", "sponsors", "orgs", "features", "marketplace", "settings", "apps", "about", "collections"}

CONSOLE_KEYWORDS: list[tuple[str, list[str]]] = [
    ("Xbox 360", ["xbox 360", "xbox360", "x360", "rexglue", "xenon"]),
    ("Xbox", ["xbox", "xemu"]),
    ("N64", ["n64", "nintendo 64", "n64recomp"]),
    ("GameCube", ["gamecube", "gcn", "dolphin"]),
    ("Wii U", ["wii u", "wiiu", "cemu"]),
    ("Wii", ["wii"]),
    ("PS4", ["ps4", "playstation 4", "cusa"]),
    ("PS3", ["ps3", "playstation 3"]),
    ("PS2", ["ps2", "playstation 2"]),
    ("PSP", ["psp"]),
    ("PS1", ["psx", "ps1", "playstation"]),
    ("SNES", ["snes", "super nintendo"]),
    ("GBA", ["gba", "game boy advance"]),
    ("GBC", ["gbc", "game boy color"]),
    ("NDS", ["nintendo ds", " nds", "ds-"]),
    ("Dreamcast", ["dreamcast"]),
    ("Saturn", ["saturn"]),
    ("Arcade", ["arcade", "mame", "cps-2", "cps2", "naomi", "neogeo"]),
    ("PC", ["ms-dos", " dos ", "pc game", "source port", "pc (windows)", "windows", "directx", "quake", "doom", "duke nukem"]),
]

PORTLIBRARY_CONSOLE_MAP = {
    "pc": "PC",
    "pc-games": "PC",
    "dos": "PC",
    "windows": "PC",
    "n64": "N64",
    "gamecube": "GameCube",
    "gc": "GameCube",
    "gcn": "GameCube",
    "wii": "Wii",
    "wii u": "Wii U",
    "wiiu": "Wii U",
    "ps1": "PS1",
    "psx": "PS1",
    "ps2": "PS2",
    "ps3": "PS3",
    "ps4": "PS4",
    "psp": "PSP",
    "xbox": "Xbox",
    "xbox 360": "Xbox 360",
    "x360": "Xbox 360",
    "snes": "SNES",
    "gba": "GBA",
    "gbc": "GBC",
    "nds": "NDS",
    "ds": "NDS",
    "dreamcast": "Dreamcast",
    "dc": "Dreamcast",
    "saturn": "Saturn",
    "arcade": "Arcade",
}


def load_blocked_repos() -> set[str]:
    blocked = set(DEFAULT_BLOCKED_REPOS)
    if REJECTED_JSON.exists():
        try:
            data = json.loads(REJECTED_JSON.read_text(encoding="utf-8"))
            for r in data.get("blocked") or []:
                if isinstance(r, str) and "/" in r:
                    blocked.add(r.strip().lower())
        except Exception as e:
            print(f"Warning: could not parse rejected.json: {e}", file=sys.stderr)
    return blocked


BLOCKED_REPOS = load_blocked_repos()


def http_get(url: str, *, github_api: bool = False, timeout: int = 20) -> tuple[int, bytes]:
    headers = {"User-Agent": USER_AGENT}
    if github_api:
        headers["Accept"] = "application/vnd.github+json"
        if TOKEN:
            headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return 0, b""


def gh_get_json(url: str):
    code, body = http_get(url, github_api=True)
    if code == 200 and body:
        try:
            return 200, json.loads(body.decode("utf-8", errors="replace"))
        except Exception:
            return code, None
    return code, None


def is_mac_asset(name: str) -> bool:
    l = name.lower()
    if not l.endswith(MAC_ASSET_EXTS):
        return False
    if "source" in l or "symbols" in l or "dsym" in l or "linux" in l or "win64" in l or "windows" in l:
        return False
    return l.endswith(".dmg") or bool(MAC_ASSET_HINT.search(l))


def pick_best_mac_asset(names: list[str]) -> str | None:
    macs = [n for n in names if is_mac_asset(n)]
    if not macs:
        return None
    def score(n: str) -> tuple[int, int, int]:
        l = n.lower()
        arch = 2 if ("arm64" in l or "apple" in l or "silicon" in l or "universal" in l) else (0 if ("x86" in l or "intel" in l or "amd64" in l) else 1)
        ext = 2 if l.endswith(".dmg") else (1 if l.endswith(".zip") else 0)
        return (arch, ext, -len(n))
    return max(macs, key=score)


def is_ipa(name: str) -> bool:
    return name.lower().endswith(".ipa")


def looks_like_port(repo: str, description: str, topics: list[str]) -> bool:
    if repo.lower() in BLOCKED_REPOS:
        return False
    text = f"{repo} {description} {' '.join(topics)}"
    if BLOCKED_RE.search(text):
        return False
    strong = bool(STRONG_PORT_RE.search(text))
    tool = bool(TOOL_RE.search(text)) and not bool(NOT_EMULATOR_RE.search(text))
    if tool and not bool(PORT_WORD_RE.search(text)):
        return False
    return strong or bool(PORT_WORD_RE.search(text))


def fork_looks_like_port(item: dict) -> bool:
    d = (item.get("description") or "").lower()
    return any(k in d for k in ("macos", "ios", "apple silicon", "iphone"))


def guess_console(repo: str, text: str, topics: list[str]) -> str:
    t = f"{repo} {text} {' '.join(topics)}".lower()
    for console, words in CONSOLE_KEYWORDS:
        if any(w in t for w in words):
            return console
    return "Other"


def normalize_console(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned in VALID_CONSOLES:
        return cleaned
    mapped = PORTLIBRARY_CONSOLE_MAP.get(cleaned.lower())
    if mapped:
        return mapped
    return None


def clean_repo_title(repo: str) -> str:
    """Turns 'owner/BanjoRecomp' or 'owner/perfect_dark' into 'Banjo Recomp' / 'Perfect Dark'."""
    name = repo.split("/")[-1]
    name = re.sub(r"[-_]+", " ", name)
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    name = re.sub(r"\bi OS\b", "iOS", name)
    name = re.sub(r"\bmac OS\b", "macOS", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name


GAME_FROM_DESC_RE = re.compile(
    r"\b(?:static\s+recompilation|recompilation|decompilation|source\s+port|native(?:\s+(?:pc|macos|ios))?\s+port|pc\s+port|macos\s+port|ios\s+port|browser\s+and\s+desktop\s+port|reimplementation|rewrite|remaster|port)\s+of\s+(?:the\s+(?:\d{4}\s+)?(?:classic\s+|original\s+)?(?:(?:ps1|ps2|ps3|ps4|n64|gba|nds|pc|xbox|xbox\s+360|gamecube|wii|snes|arcade|playstation(?:\s+\d)?)\s+)?(?:game\s+)?)?([^.!?\n;()]{2,72})",
    re.IGNORECASE,
)


def extract_game_from_description(description: str) -> str | None:
    """Deterministically extracts the actual game title from standard port descriptions."""
    if not description:
        return None
    m = GAME_FROM_DESC_RE.search(description)
    if not m:
        return None
    title = m.group(1).strip(" \t-–—:,\"'")
    # Trim trailing platform/purpose clauses ("for Windows", "to modern systems", "with Metal", "in C++")
    title = re.split(
        r"\s+(?:for|to|on|in|with|using|written|targeting|via|built|running|based)\b",
        title,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" \t-–—:,\"'")
    if len(title) < 2 or len(title) > 68:
        return None
    if re.match(r"^(a|an|the)\s+(game|classic|original|pc|console)$", title, re.I):
        return None
    return title


def extract_github_repos(text: str) -> set[str]:
    out: set[str] = set()
    for owner, name in GH_REPO_RE.findall(text):
        if owner.lower() in IGNORED_OWNERS:
            continue
        if name.endswith(".git"):
            name = name[:-4]
        name = name.rstrip(".")
        if not name or name.lower() in {"issues", "pulls", "releases", "wiki", "actions"}:
            continue
        out.add(f"{owner}/{name}")
    return out


def collect_catalog_repos() -> list[str]:
    repos: set[str] = set()
    if REPOS_TXT.exists():
        for line in REPOS_TXT.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "/" in line:
                repos.add(line)
    if PORTS_JSON.exists():
        try:
            ports = json.loads(PORTS_JSON.read_text(encoding="utf-8"))
            for p in ports:
                for key in ("mac", "ios"):
                    for spec in p.get(key) or []:
                        repo = (spec.get("repo") or "").strip()
                        if repo and "/" in repo:
                            repos.add(repo)
        except Exception as e:
            print(f"Warning: could not parse ports.json: {e}", file=sys.stderr)
    return sorted(repos, key=str.lower)


def compact_release(rel: dict) -> dict | None:
    tag = rel.get("tag_name")
    if not tag or rel.get("draft"):
        return None
    assets = []
    for a in rel.get("assets") or []:
        name = a.get("name")
        url = a.get("browser_download_url")
        if name and url:
            assets.append({"name": name, "url": url, "size": int(a.get("size") or 0)})
    notes = (rel.get("body") or "").strip()
    if len(notes) > 4000:
        notes = notes[:3997] + "..."
    return {
        "tag": tag,
        "name": (rel.get("name") or "").strip() or tag,
        "date": rel.get("published_at"),
        "page": rel.get("html_url"),
        "notes": notes,
        "assets": assets,
    }


def fetch_repo_releases(repo: str) -> tuple[str, list[dict]]:
    code, data = gh_get_json(f"https://api.github.com/repos/{repo}/releases?per_page=20")
    if code != 200 or not isinstance(data, list):
        return repo, []
    parsed = [r for r in (compact_release(x) for x in data) if r is not None]
    if not parsed:
        return repo, []
    kept: list[dict] = []
    seen_tags: set[str] = set()
    for r in parsed:
        if len(kept) >= 6:
            break
        if r["tag"] in seen_tags:
            continue
        if r["assets"] or not kept:
            kept.append(r)
            seen_tags.add(r["tag"])
    return repo, kept


def build_releases_index(catalog_repos: list[str]) -> dict:
    print(f"Fetching releases for {len(catalog_repos)} catalog repos...")
    repos_map: dict[str, list[dict]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for repo, rels in pool.map(fetch_repo_releases, catalog_repos):
            if rels:
                repos_map[repo.lower()] = rels
    print(f"Indexed releases for {len(repos_map)}/{len(catalog_repos)} catalog repos.")
    return {
        "updatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repos": dict(sorted(repos_map.items())),
    }


def check_catalog_health(releases_data: dict) -> dict:
    """Checks every release spec in ports.json against live releases.json assets."""
    repos_map = releases_data.get("repos") or {}
    broken: list[dict] = []
    checked = 0
    if PORTS_JSON.exists():
        try:
            ports = json.loads(PORTS_JSON.read_text(encoding="utf-8"))
        except Exception:
            ports = []
        for p in ports:
            for platform in ("mac", "ios"):
                for spec in p.get(platform) or []:
                    if spec.get("kind") != "release":
                        continue
                    repo = (spec.get("repo") or "").strip()
                    pattern = spec.get("asset") or ""
                    if not repo or not pattern:
                        continue
                    checked += 1
                    rels = repos_map.get(repo.lower()) or []
                    all_assets = [a["name"] for r in rels for a in (r.get("assets") or []) if a.get("name")]
                    if not rels:
                        broken.append({
                            "portId": p.get("id"),
                            "name": p.get("name"),
                            "platform": platform,
                            "repo": repo,
                            "pattern": pattern,
                            "reason": "no_releases_found",
                            "suggestedAsset": None,
                        })
                        continue
                    try:
                        matched = any(re.search(pattern, name) for name in all_assets)
                    except re.error as err:
                        broken.append({
                            "portId": p.get("id"),
                            "name": p.get("name"),
                            "platform": platform,
                            "repo": repo,
                            "pattern": pattern,
                            "reason": f"invalid_regex: {err}",
                            "suggestedAsset": None,
                        })
                        continue
                    if not matched:
                        latest_assets = [a["name"] for a in (rels[0].get("assets") or []) if a.get("name")]
                        suggested = (
                            pick_best_mac_asset(latest_assets or all_assets)
                            if platform == "mac"
                            else next((n for n in (latest_assets or all_assets) if is_ipa(n)), None)
                        )
                        broken.append({
                            "portId": p.get("id"),
                            "name": p.get("name"),
                            "platform": platform,
                            "repo": repo,
                            "pattern": pattern,
                            "reason": "pattern_no_longer_matches",
                            "latestTag": rels[0].get("tag"),
                            "availableAssets": (latest_assets or all_assets)[:12],
                            "suggestedAsset": suggested,
                        })
    print(f"Catalog health check: {checked} release specs checked, {len(broken)} issues found.")
    return {
        "updatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checked": checked,
        "broken": broken,
    }


def fetch_portlibrary_hints(max_pages: int = 220) -> dict[str, dict]:
    """Harvests non-Switch open-source GitHub repos + game/console/summary hints from portlibrary.com."""
    code, body = http_get("https://portlibrary.com/library/", timeout=15)
    if code != 200 or not body:
        return {}
    html = body.decode("utf-8", errors="replace")

    cards: list[tuple[str, str | None]] = []
    seen_hrefs: set[str] = set()
    card_re = re.compile(
        r'data-n="([^"]+)"[^>]*?(?:data-s="([^"]*)")?[^>]*>\s*<a[^>]+href="(/port/[^"]+)"(.*?)</a>',
        re.S | re.I,
    )
    for m in card_re.finditer(html):
        meta, data_s, href, inner = m.group(1), m.group(2) or "", m.group(3), m.group(4)
        if BLOCKED_RE.search(meta) or BLOCKED_RE.search(data_s):
            continue
        if href in seen_hrefs:
            continue
        seen_hrefs.add(href)
        badge_m = re.search(r'class="[^"]*poster-console[^"]*"[^>]*>([^<]+)<', inner, re.I)
        console_raw = html_lib.unescape(badge_m.group(1)).strip() if badge_m else data_s
        cards.append((href, normalize_console(console_raw)))

    if not cards:
        for href in sorted(set(re.findall(r'href="(/port/[^"]+)"', html))):
            if not BLOCKED_RE.search(href) and href not in seen_hrefs:
                seen_hrefs.add(href)
                cards.append((href, None))

    cards = cards[:max_pages]
    print(f"Scanning {len(cards)} non-Switch PortLibrary pages for repos & game metadata...")
    hints: dict[str, dict] = {}

    def scan_page(item: tuple[str, str | None]) -> list[tuple[str, dict]]:
        href, console_hint = item
        c, b = http_get(f"https://portlibrary.com{href}", timeout=12)
        if c != 200 or not b:
            return []
        page_html = b.decode("utf-8", errors="replace")
        if BLOCKED_RE.search(page_html):
            return []
        h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.S | re.I)
        game = html_lib.unescape(re.sub(r"<[^>]+>", "", h1_m.group(1))).strip() if h1_m else ""
        desc_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', page_html, re.I)
        summary = html_lib.unescape(desc_m.group(1)).strip() if desc_m else ""
        repos = [r for r in extract_github_repos(page_html) if r.lower() not in BLOCKED_REPOS]
        out: list[tuple[str, dict]] = []
        for r in repos:
            hint: dict = {"repo": r, "source": "portlibrary"}
            if game:
                hint["game"] = game
            if console_hint:
                hint["console"] = console_hint
            if summary:
                hint["summary"] = summary
            out.append((r.lower(), hint))
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for pairs in pool.map(scan_page, cards):
            for key, hint in pairs:
                if key not in hints:
                    hints[key] = hint
    print(f"Harvested {len(hints)} GitHub repos with metadata from PortLibrary.")
    return hints


def fetch_awesome_list_hints() -> dict[str, dict]:
    """Reads awesome-list READMEs and preserves nearby game titles where structured."""
    hints: dict[str, dict] = {}
    details_re = re.compile(r"<details>\s*<summary>\s*(?:<strong>)?([^<]+?)(?:</strong>)?\s*</summary>(.*?)</details>", re.S | re.I)

    for list_url in AWESOME_LISTS:
        code, body = http_get(list_url, timeout=15)
        if code != 200 or not body:
            continue
        text = body.decode("utf-8", errors="replace")
        default_console = "Xbox 360" if "x360" in list_url.lower() else None

        # Structured <details><summary>Game Title</summary>...</details> blocks
        for m in details_re.finditer(text):
            game_title = html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
            block = m.group(2)
            if BLOCKED_RE.search(game_title) or BLOCKED_RE.search(block):
                continue
            for r in extract_github_repos(block):
                if r.lower() in BLOCKED_REPOS:
                    continue
                hint: dict = {"repo": r, "source": "awesome"}
                if game_title:
                    hint["game"] = game_title
                if default_console:
                    hint["console"] = default_console
                hints.setdefault(r.lower(), hint)

        # Fallback: any remaining GitHub links in the list
        for r in extract_github_repos(text):
            if r.lower() in BLOCKED_REPOS:
                continue
            hint = {"repo": r, "source": "awesome"}
            if default_console:
                hint["console"] = default_console
            hints.setdefault(r.lower(), hint)

    print(f"Harvested {len(hints)} GitHub repos from curated awesome lists.")
    return hints


def enrich_candidates_with_models(candidates: list[dict], max_enrich: int = 80) -> int:
    """
    Uses GitHub Models (free with GITHUB_TOKEN `models: read`) to resolve cryptic repo names
    into real game titles, clean display names, normalized consoles, and 1-line summaries.
    Cached via `enriched: True` so each repo is only enriched once.
    Returns count of newly enriched candidates.
    """
    if not ENABLE_AI_ENRICH or not TOKEN:
        return 0

    todo = [c for c in candidates if not c.get("enriched")]
    if not todo:
        return 0
    # Enrich highest-star & newest candidates first.
    todo.sort(key=lambda c: (1 if c.get("source") else 0, c.get("stars") or 0, c.get("releaseDate") or ""), reverse=True)
    todo = todo[:max_enrich]

    print(f"Enriching {len(todo)} candidates via GitHub Models ({MODELS_MODEL})...")
    enriched_count = 0
    batch_size = 18

    system_prompt = (
        "You are a concise video-game preservation cataloger for a macOS/iOS native game ports directory. "
        "Given a JSON array of GitHub repositories, return a JSON object {\"items\": [...]} with one object per input repo:\n"
        "- repo: exact owner/name string from input\n"
        "- isGamePort: boolean — true ONLY if this is a native port, static recompilation, decompilation, or source port of a specific video game (or small series of games). "
        "Return false for general emulators, SDKs, frameworks, launchers, mod managers, tools, non-game apps, or Nintendo Switch / Switch 2 ports.\n"
        "- game: human-readable title of the actual game being ported (e.g. \"The Legend of Zelda: Majora's Mask\", \"Perfect Dark\", \"WipEout\"). Never return a raw owner/repo slug.\n"
        "- displayName: clean short port/project name (e.g. \"2Ship2Harkinian\", \"WipEout Rewrite\", \"OpenMW\").\n"
        "- console: original platform, strictly one of: " + ", ".join(VALID_CONSOLES) + ".\n"
        "- summary: 1 crisp plain-English sentence (<= 130 chars) explaining what game this ports and what makes it notable. No markdown, no emojis.\n"
        "Respond with valid JSON only."
    )

    by_repo = {c["repo"].lower(): c for c in candidates}

    for i in range(0, len(todo), batch_size):
        batch = todo[i : i + batch_size]
        payload_items = [
            {
                "repo": c["repo"],
                "description": (c.get("description") or "")[:240],
                "topics": (c.get("topics") or [])[:8],
                "hintGame": c.get("game") or "",
                "hintConsole": c.get("console") or "",
                "macAsset": c.get("macAsset") or "",
                "iosAsset": c.get("iosAsset") or "",
            }
            for c in batch
        ]
        body = json.dumps({
            "model": MODELS_MODEL,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload_items, ensure_ascii=False)},
            ],
        }).encode("utf-8")

        req = urllib.request.Request(
            MODELS_ENDPOINT,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace").strip()
                if not raw_text:
                    print(f"GitHub Models returned empty body (HTTP {resp.status}) — keeping deterministic fallback.", file=sys.stderr)
                    break
                raw = json.loads(raw_text)
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:240]
            except Exception:
                pass
            print(f"GitHub Models HTTP {e.code}: {err_body} — keeping deterministic fallback.", file=sys.stderr)
            break
        except Exception as e:
            print(f"GitHub Models error: {e} — keeping deterministic fallback.", file=sys.stderr)
            break

        try:
            content = (raw["choices"][0]["message"]["content"] or "").strip()
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
            parsed = json.loads(content)
            items = parsed.get("items") if isinstance(parsed, dict) else parsed
            if not isinstance(items, list):
                continue
        except Exception as e:
            print(f"Could not parse GitHub Models JSON: {e}", file=sys.stderr)
            continue

        for item in items:
            if not isinstance(item, dict):
                continue
            key = (item.get("repo") or "").strip().lower()
            target = by_repo.get(key)
            if not target:
                continue
            if item.get("isGamePort") is False:
                target["_rejectedByModel"] = True
                continue
            game = (item.get("game") or "").strip()
            disp = (item.get("displayName") or "").strip()
            cons = normalize_console(item.get("console"))
            summ = (item.get("summary") or "").strip()
            if game and not BLOCKED_RE.search(game):
                target["game"] = game
            if disp and not BLOCKED_RE.search(disp):
                target["displayName"] = disp
            if cons:
                target["console"] = cons
            if summ and not BLOCKED_RE.search(summ):
                target["summary"] = summ[:180]
            target["enriched"] = True
            enriched_count += 1
        time.sleep(0.4)

    print(f"Enriched {enriched_count} candidates via GitHub Models.")
    return enriched_count


def apply_deterministic_enrichment(c: dict, hint: dict | None) -> None:
    """Fills clean fallback game/displayName/console/summary even without AI."""
    if hint:
        if hint.get("source") and not c.get("source"):
            c["source"] = hint["source"]
        if hint.get("game") and not c.get("game"):
            c["game"] = hint["game"]
        if hint.get("console") and (not c.get("console") or c.get("console") == "Other"):
            c["console"] = hint["console"]
        if hint.get("summary") and not c.get("summary"):
            c["summary"] = hint["summary"][:180]

    if not c.get("displayName"):
        c["displayName"] = clean_repo_title(c["repo"])

    if not c.get("game"):
        extracted = extract_game_from_description(c.get("description") or "")
        if extracted and not BLOCKED_RE.search(extracted):
            c["game"] = extracted

    if not c.get("console"):
        c["console"] = guess_console(c["repo"], f"{c.get('description', '')} {c.get('summary', '')}", c.get("topics") or [])

    if not c.get("summary"):
        desc = (c.get("description") or "").strip()
        if desc:
            c["summary"] = desc[:180]


def build_discovered_index(catalog_repos: list[str]) -> dict:
    catalog_lower = {r.lower() for r in catalog_repos}
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=240)).strftime("%Y-%m-%d")
    repos: dict[str, dict] = {}
    hints: dict[str, dict] = {}
    curated_source: set[str] = set()

    print("Running GitHub search queries...")
    for q in QUERIES:
        encoded = urllib.parse.quote(f"{q} pushed:>{since}")
        url = f"https://api.github.com/search/repositories?q={encoded}&sort=updated&order=desc&per_page=50"
        code, data = gh_get_json(url)
        if code in (403, 429):
            print("Rate limit hit during search; stopping search queries.", file=sys.stderr)
            break
        if code != 200 or not isinstance(data, dict):
            continue
        for item in data.get("items") or []:
            full_name = item.get("full_name")
            if not full_name:
                continue
            if item.get("fork") and not fork_looks_like_port(item):
                continue
            repos[full_name] = item
        time.sleep(0.25)

    for key, hint in fetch_awesome_list_hints().items():
        curated_source.add(key)
        hints[key] = hint
        if hint["repo"] not in repos:
            repos[hint["repo"]] = {}

    for key, hint in fetch_portlibrary_hints(max_pages=220).items():
        curated_source.add(key)
        # PortLibrary has richer structured metadata than awesome-list fallbacks.
        merged = dict(hints.get(key) or {})
        merged.update(hint)
        hints[key] = merged
        if hint["repo"] not in repos:
            repos[hint["repo"]] = {}

    # Preserve existing valid discovered candidates (and their cached enrichments) across runs.
    prior: dict[str, dict] = {}
    if DISCOVERED_OUT.exists():
        try:
            old = json.loads(DISCOVERED_OUT.read_text(encoding="utf-8"))
            for c in old.get("candidates") or []:
                r = c.get("repo")
                if r and looks_like_port(r, c.get("description") or "", c.get("topics") or []):
                    prior[r.lower()] = c
                    if r not in repos:
                        repos[r] = {}
        except Exception:
            pass

    unique_repos: dict[str, str] = {}
    for r in repos:
        rl = r.lower()
        if rl in catalog_lower or rl in BLOCKED_REPOS:
            continue
        if rl not in unique_repos or (repos[r] and not repos.get(unique_repos[rl])):
            unique_repos[rl] = r

    ordered = sorted(
        unique_repos.values(),
        key=lambda r: (
            1 if r.lower() in curated_source else 0,
            repos[r].get("pushed_at") or "",
            repos[r].get("stargazers_count") or 0,
        ),
        reverse=True,
    )[:750]

    print(f"Checking releases for {len(ordered)} non-catalog candidate repos...")

    def inspect_candidate(repo: str) -> dict | None:
        code, rels = gh_get_json(f"https://api.github.com/repos/{repo}/releases?per_page=8")
        if code != 200 or not isinstance(rels, list):
            return prior.get(repo.lower()) if code in (403, 429, 0) else None

        mac_asset = None
        ios_asset = None
        release_tag = None
        release_date = None
        for r in rels:
            if r.get("draft"):
                continue
            names = [a.get("name") for a in (r.get("assets") or []) if a.get("name")]
            mac = pick_best_mac_asset(names)
            ipa = next((n for n in names if is_ipa(n)), None)
            if not mac and not ipa:
                continue
            if release_tag is None:
                release_tag = r.get("tag_name")
                release_date = r.get("published_at")
            if mac_asset is None and mac:
                mac_asset = mac
            if ios_asset is None and ipa:
                ios_asset = ipa
            if mac_asset and ios_asset:
                break

        if not mac_asset and not ios_asset:
            return None

        meta = repos.get(repo) or {}
        if "stargazers_count" not in meta:
            mcode, info = gh_get_json(f"https://api.github.com/repos/{repo}")
            if mcode == 200 and isinstance(info, dict):
                meta = info

        desc = (meta.get("description") or "").strip()
        topics = meta.get("topics") or []
        if not looks_like_port(repo, desc, topics):
            return None

        full = meta.get("full_name") or repo
        prev = prior.get(full.lower()) or prior.get(repo.lower()) or {}

        entry: dict = {
            "repo": full,
            "description": desc,
            "stars": int(meta.get("stargazers_count") or 0),
            "topics": topics,
            "pushed": meta.get("pushed_at"),
            "releaseTag": release_tag,
            "releaseDate": release_date,
            "macAsset": mac_asset,
            "iosAsset": ios_asset,
        }
        # Carry forward cached enrichment fields if present.
        for field in ("game", "displayName", "console", "summary", "source", "enriched"):
            if prev.get(field) is not None:
                entry[field] = prev[field]

        apply_deterministic_enrichment(entry, hints.get(full.lower()) or hints.get(repo.lower()))
        return entry

    candidates_by_key: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(inspect_candidate, ordered):
            if res and res.get("repo"):
                candidates_by_key[res["repo"].lower()] = res

    candidates = list(candidates_by_key.values())
    enrich_candidates_with_models(candidates, max_enrich=80)

    # Filter out any repo flagged as a non-game tool/emulator/Switch port by the model.
    kept: list[dict] = []
    for c in candidates:
        if c.pop("_rejectedByModel", False):
            continue
        text_check = f"{c.get('game', '')} {c.get('displayName', '')} {c.get('summary', '')}"
        if BLOCKED_RE.search(text_check):
            continue
        kept.append(c)

    kept.sort(
        key=lambda c: (c.get("releaseDate") or "", c.get("stars") or 0),
        reverse=True,
    )
    print(f"Found {len(kept)} verified non-catalog port candidates with Mac/iOS downloads.")
    return {
        "updatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidates": kept,
    }


def main() -> int:
    catalog_repos = collect_catalog_repos()
    releases_data = build_releases_index(catalog_repos)
    health_data = check_catalog_health(releases_data)
    discovered_data = build_discovered_index(catalog_repos)

    RECOMP_DIR.mkdir(parents=True, exist_ok=True)
    RELEASES_OUT.write_text(
        json.dumps(releases_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    DISCOVERED_OUT.write_text(
        json.dumps(discovered_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    HEALTH_OUT.write_text(
        json.dumps(health_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print("Wrote recomp-hub/releases.json, recomp-hub/discovered.json, and recomp-hub/health.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
