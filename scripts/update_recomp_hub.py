#!/usr/bin/env python3
"""
Refreshes Sessionist Direct's shared Recomp Hub feeds:
  - recomp-hub/releases.json   : Latest Mac/iOS GitHub releases for every catalog port
  - recomp-hub/discovered.json : Newly discovered open-source Mac/iOS ports across GitHub,
                                 curated awesome-recomp lists, and PortLibrary (non-Switch)

Runs in GitHub Actions with GITHUB_TOKEN so Sessionist Direct users get instant release
updates and Discover results over raw.githubusercontent.com with zero GitHub token or
API rate limit.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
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
RELEASES_OUT = RECOMP_DIR / "releases.json"
DISCOVERED_OUT = RECOMP_DIR / "discovered.json"

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
USER_AGENT = "Sessionist-RecompHub-Indexer/1.1"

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

# Known non-game tools, launchers, emulators, and unrelated indie games that match "recomp"/"port".
BLOCKED_REPOS = {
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
    if "source" in l or "symbols" in l or "dsym" in l:
        return False
    return l.endswith(".dmg") or bool(MAC_ASSET_HINT.search(l))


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


def fetch_portlibrary_repos(max_pages: int = 200) -> set[str]:
    """Harvests non-Switch open-source GitHub repos listed on portlibrary.com."""
    code, body = http_get("https://portlibrary.com/library/", timeout=15)
    if code != 200 or not body:
        return set()
    html = body.decode("utf-8", errors="replace")
    links: list[str] = []
    for m in re.finditer(r'data-n="([^"]+)"[^>]*>.*?href="(/port/[^"]+)"', html, re.S):
        meta, href = m.group(1), m.group(2)
        if BLOCKED_RE.search(meta):
            continue
        if href not in links:
            links.append(href)
    if not links:
        for href in sorted(set(re.findall(r'href="(/port/[^"]+)"', html))):
            if not BLOCKED_RE.search(href):
                links.append(href)

    links = links[:max_pages]
    print(f"Scanning {len(links)} non-Switch PortLibrary pages for upstream GitHub repos...")
    found: set[str] = set()

    def scan_page(href: str) -> set[str]:
        c, b = http_get(f"https://portlibrary.com{href}", timeout=12)
        if c != 200 or not b:
            return set()
        page_html = b.decode("utf-8", errors="replace")
        if BLOCKED_RE.search(page_html):
            return set()
        return {r for r in extract_github_repos(page_html) if r.lower() not in BLOCKED_REPOS}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(scan_page, links):
            found.update(res)
    print(f"Harvested {len(found)} GitHub repos from PortLibrary.")
    return found


def build_discovered_index(catalog_repos: list[str]) -> dict:
    catalog_lower = {r.lower() for r in catalog_repos}
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=240)).strftime("%Y-%m-%d")
    repos: dict[str, dict] = {}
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

    print("Reading curated awesome lists...")
    for list_url in AWESOME_LISTS:
        code, body = http_get(list_url, timeout=15)
        if code != 200 or not body:
            continue
        for r in extract_github_repos(body.decode("utf-8", errors="replace")):
            curated_source.add(r.lower())
            if r not in repos:
                repos[r] = {}

    for r in fetch_portlibrary_repos(max_pages=200):
        curated_source.add(r.lower())
        if r not in repos:
            repos[r] = {}

    # Preserve existing valid discovered candidates across runs so older gems don't disappear.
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

    # Skip repos already in catalog (releases.json already covers them) and blocked repos.
    # Prioritize curated sources (awesome lists + PortLibrary) AND recently pushed search hits equally.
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
            mac = next((n for n in names if is_mac_asset(n)), None)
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

        return {
            "repo": meta.get("full_name") or repo,
            "description": desc,
            "stars": int(meta.get("stargazers_count") or 0),
            "topics": topics,
            "pushed": meta.get("pushed_at"),
            "releaseTag": release_tag,
            "releaseDate": release_date,
            "macAsset": mac_asset,
            "iosAsset": ios_asset,
        }

    candidates_by_key: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for res in pool.map(inspect_candidate, ordered):
            if res and res.get("repo"):
                candidates_by_key[res["repo"].lower()] = res

    candidates = sorted(
        candidates_by_key.values(),
        key=lambda c: (c.get("releaseDate") or "", c.get("stars") or 0),
        reverse=True,
    )
    print(f"Found {len(candidates)} verified non-catalog port candidates with Mac/iOS downloads.")
    return {
        "updatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidates": candidates,
    }


def main() -> int:
    catalog_repos = collect_catalog_repos()
    releases_data = build_releases_index(catalog_repos)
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
    print("Wrote recomp-hub/releases.json and recomp-hub/discovered.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
