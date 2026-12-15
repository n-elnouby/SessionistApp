#!/usr/bin/env python3
"""
Automated Curation PR Builder for Sessionist Direct's Recomp Hub (`recomp-hub/ports.json`).

1. Selects high-signal new port candidates from `recomp-hub/discovered.json` that aren't
   already in `ports.json`, `repos.txt`, or `recomp-hub/rejected.json`.
2. Verifies each candidate's live GitHub release assets and asserts every generated regex
   matches a real Apple Silicon / universal macOS download or iOS `.ipa`.
3. Optionally refines metadata via GitHub Models (`models: read`) with strict Switch /
   emulator / tool guardrails.
4. Repairs any broken asset regexes flagged in `recomp-hub/health.json` when a clear
   replacement asset exists in the upstream repo's latest release.
5. Writes updated `recomp-hub/ports.json` and a readable PR summary markdown file.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from update_recomp_hub import (
    BLOCKED_RE,
    BLOCKED_REPOS,
    MODELS_ENDPOINT,
    MODELS_MODEL,
    PORTS_JSON,
    REJECTED_JSON,
    DISCOVERED_OUT,
    HEALTH_OUT,
    USER_AGENT,
    VALID_CONSOLES,
    clean_repo_title,
    collect_catalog_repos,
    gh_get_json,
    is_ipa,
    is_mac_asset,
    looks_like_port,
    normalize_console,
    pick_best_mac_asset,
)

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
MAX_PER_PR = int(os.environ.get("MAX_CURATE_PER_PR", "12"))
MIN_STARS = int(os.environ.get("MIN_CURATE_STARS", "10"))
PR_BODY_PATH = Path(os.environ.get("PR_BODY_PATH", "/tmp/curate_pr_body.md"))

CONSOLE_INPUT_DEFAULTS = {
    "N64": ("N64 ROM (.z64)", ["z64", "n64", "v64"]),
    "GameCube": ("GameCube ISO / RVZ", ["iso", "rvz", "gcm"]),
    "Wii": ("Wii ISO / WBFS", ["iso", "wbfs", "rvz"]),
    "Wii U": ("Wii U Game Dump", []),
    "Xbox 360": ("Xbox 360 Disc / ISO", ["iso", "xex"]),
    "Xbox": ("Original Xbox Disc / ISO", ["iso", "xbe"]),
    "PS1": ("PlayStation 1 Disc Image", ["bin", "cue", "chd", "iso"]),
    "PS2": ("PlayStation 2 ISO", ["iso", "chd"]),
    "PS3": ("PlayStation 3 Game Dump", []),
    "PS4": ("PlayStation 4 Game Dump", []),
    "PSP": ("PSP ISO / CSO", ["iso", "cso"]),
    "SNES": ("SNES ROM (.sfc / .smc)", ["sfc", "smc"]),
    "GBA": ("GBA ROM (.gba)", ["gba"]),
    "GBC": ("Game Boy Color ROM (.gbc)", ["gbc", "gb"]),
    "NDS": ("Nintendo DS ROM (.nds)", ["nds"]),
    "Dreamcast": ("Dreamcast GDI / CHD", ["gdi", "chd", "cdi"]),
    "Saturn": ("Sega Saturn Disc Image", ["bin", "cue", "chd", "iso"]),
    "Arcade": ("Arcade ROM Set", ["zip"]),
    "PC": ("Original PC Game Files", []),
    "Other": ("Original Game Files", []),
}


def load_rejected() -> tuple[set[str], set[str]]:
    blocked = set(BLOCKED_REPOS)
    skip_curation: set[str] = set()
    if REJECTED_JSON.exists():
        try:
            data = json.loads(REJECTED_JSON.read_text(encoding="utf-8"))
            for r in data.get("blocked") or []:
                if isinstance(r, str) and "/" in r:
                    blocked.add(r.strip().lower())
            for r in data.get("skipCuration") or []:
                if isinstance(r, str) and "/" in r:
                    skip_curation.add(r.strip().lower())
        except Exception as e:
            print(f"Warning: could not parse rejected.json: {e}", file=sys.stderr)
    return blocked, skip_curation


def make_port_id(repo: str, existing_ids: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", repo.split("/")[-1].lower())
    if not slug:
        slug = re.sub(r"[^a-z0-9]+", "", repo.lower())
    if slug not in existing_ids:
        return slug
    full_slug = re.sub(r"[^a-z0-9]+", "-", repo.lower()).strip("-")
    return full_slug


def pattern_for_asset(asset_name: str, all_assets: list[str], platform: str) -> str:
    """
    Creates a version-agnostic regex for `asset_name` and verifies it matches `asset_name`
    without accidentally matching wrong-platform assets (Windows/Linux/source).
    """
    escaped = re.escape(asset_name)
    # Generalize semantic versions / dates / short commit hashes inside filenames.
    general = re.sub(r"v?[0-9]+(?:\\\.[0-9]+)+", r"v?[0-9][0-9.]*", escaped)
    general = re.sub(r"20[0-9]{2}[-_\\.]?[0-9]{2}[-_\\.]?[0-9]{2}", r"[0-9._-]+", general)
    general = re.sub(r"-[0-9a-f]{7,10}(?=\\\.|-)", r"-[0-9a-f]+", general, flags=re.I)
    candidate_pat = f"(?i)^{general}$"

    def is_valid(pat: str) -> bool:
        try:
            rx = re.compile(pat)
        except re.error:
            return False
        if not rx.search(asset_name):
            return False
        for other in all_assets:
            if rx.search(other):
                if platform == "mac" and not is_mac_asset(other):
                    return False
                if platform == "ios" and not is_ipa(other):
                    return False
        return True

    if is_valid(candidate_pat):
        return candidate_pat
    exact = f"(?i)^{escaped}$"
    if is_valid(exact):
        return exact
    return escaped


def verify_live_assets(repo: str) -> tuple[str | None, str | None, list[str]]:
    code, rels = gh_get_json(f"https://api.github.com/repos/{repo}/releases?per_page=8")
    if code != 200 or not isinstance(rels, list):
        return None, None, []
    mac_asset = None
    ios_asset = None
    all_assets: list[str] = []
    for r in rels:
        if r.get("draft"):
            continue
        names = [a.get("name") for a in (r.get("assets") or []) if a.get("name")]
        all_assets.extend(names)
        if mac_asset is None:
            mac_asset = pick_best_mac_asset(names)
        if ios_asset is None:
            ios_asset = next((n for n in names if is_ipa(n)), None)
        if mac_asset and ios_asset:
            break
    return mac_asset, ios_asset, all_assets


def review_batch_with_models(batch: list[dict]) -> dict[str, dict]:
    """Final quality gate + clean field drafting via GitHub Models (free with `models: read`)."""
    if not TOKEN or not batch:
        return {}
    prompt = (
        "You are curating entries for Sessionist's public macOS/iOS native game ports catalog (ports.json). "
        "For each input repo, return a JSON object {\"items\": [...]} where each item has:\n"
        "- repo: exact owner/name\n"
        "- approve: boolean — true ONLY if this is a legitimate native port, recompilation, decompilation, or source port of a real game "
        "(NOT an emulator, SDK, launcher, game engine demo, homebrew clone, mod manager, or Nintendo Switch / Switch 2 port).\n"
        "- name: clean port/project name (e.g. \"Banjo: Recompiled\", \"OpenGOAL\", \"WipEout Rewrite\")\n"
        "- game: exact official video game title (e.g. \"Banjo-Kazooie\", \"Jak and Daxter: The Precursor Legacy\")\n"
        "- console: strictly one of " + ", ".join(VALID_CONSOLES) + "\n"
        "- status: one of \"Playable\", \"Beta\", \"Alpha\", \"Pre-alpha\"\n"
        "- notes: 1-2 concise plain-English sentences explaining what this port is. Mention 'Requires your own game files.' if appropriate.\n"
        "- inputLabel: short label for user-supplied game files (e.g. \"N64 ROM (.z64)\", \"Original PC Game Files\", \"PS2 ISO\")\n"
        "Respond with valid JSON only."
    )
    payload = [
        {
            "repo": c["repo"],
            "displayName": c.get("displayName") or "",
            "game": c.get("game") or "",
            "console": c.get("console") or "",
            "stars": c.get("stars") or 0,
            "description": (c.get("description") or "")[:240],
            "summary": (c.get("summary") or "")[:180],
            "topics": (c.get("topics") or [])[:8],
            "macAsset": c.get("macAsset") or "",
            "iosAsset": c.get("iosAsset") or "",
            "source": c.get("source") or "github",
        }
        for c in batch
    ]
    body = json.dumps({
        "model": MODELS_MODEL,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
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
                return {}
            raw = json.loads(raw_text)
        content = (raw["choices"][0]["message"]["content"] or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
        parsed = json.loads(content)
        items = parsed.get("items") if isinstance(parsed, dict) else parsed
        if not isinstance(items, list):
            return {}
        return {
            (x.get("repo") or "").strip().lower(): x
            for x in items
            if isinstance(x, dict) and x.get("repo")
        }
    except Exception as e:
        print(f"GitHub Models curation review unavailable ({e}); using deterministic rules.", file=sys.stderr)
        return {}


def apply_health_fixes(ports: list[dict]) -> tuple[list[dict], list[dict]]:
    """Fixes broken regexes in ports.json when health.json found a clear replacement asset."""
    fixed: list[dict] = []
    unfixed: list[dict] = []
    if not HEALTH_OUT.exists():
        return fixed, unfixed
    try:
        health = json.loads(HEALTH_OUT.read_text(encoding="utf-8"))
    except Exception:
        return fixed, unfixed

    by_id = {p.get("id"): p for p in ports if p.get("id")}
    for issue in health.get("broken") or []:
        port = by_id.get(issue.get("portId"))
        suggested = issue.get("suggestedAsset")
        platform = issue.get("platform")
        repo = issue.get("repo")
        if not port or not suggested or platform not in ("mac", "ios"):
            unfixed.append(issue)
            continue
        all_assets = issue.get("availableAssets") or [suggested]
        new_pattern = pattern_for_asset(suggested, all_assets, platform)
        updated = False
        for spec in port.get(platform) or []:
            if spec.get("kind") == "release" and (spec.get("repo") or "").lower() == (repo or "").lower():
                old_pat = spec.get("asset")
                if old_pat != new_pattern:
                    spec["asset"] = new_pattern
                    fixed.append({
                        "name": port.get("name"),
                        "platform": platform,
                        "repo": repo,
                        "oldPattern": old_pat,
                        "newPattern": new_pattern,
                        "matchedAsset": suggested,
                    })
                    updated = True
        if not updated:
            unfixed.append(issue)
    return fixed, unfixed


def main() -> int:
    ports: list[dict] = json.loads(PORTS_JSON.read_text(encoding="utf-8")) if PORTS_JSON.exists() else []
    discovered = json.loads(DISCOVERED_OUT.read_text(encoding="utf-8")) if DISCOVERED_OUT.exists() else {}
    catalog_lower = {r.lower() for r in collect_catalog_repos()}
    blocked, skip_curation = load_rejected()
    existing_ids = {p.get("id", "") for p in ports}

    # 1. Check broken existing asset patterns first
    fixed_assets, unfixed_assets = apply_health_fixes(ports)

    # 2. Pick high-signal new candidates from discovered.json
    pool: list[dict] = []
    for c in discovered.get("candidates") or []:
        repo = (c.get("repo") or "").strip()
        if not repo or "/" not in repo:
            continue
        rl = repo.lower()
        if rl in catalog_lower or rl in blocked or rl in skip_curation:
            continue
        if not (c.get("macAsset") or c.get("iosAsset")):
            continue
        stars = int(c.get("stars") or 0)
        from_curated = c.get("source") in ("portlibrary", "awesome")
        if not from_curated and stars < MIN_STARS:
            continue
        if not looks_like_port(repo, c.get("description") or "", c.get("topics") or []):
            continue
        check_text = f"{c.get('game', '')} {c.get('displayName', '')} {c.get('summary', '')}"
        if BLOCKED_RE.search(check_text):
            continue
        pool.append(c)

    pool.sort(
        key=lambda c: (
            1 if c.get("source") in ("portlibrary", "awesome") else 0,
            1 if (c.get("macAsset") and c.get("iosAsset")) else 0,
            int(c.get("stars") or 0),
            c.get("releaseDate") or "",
        ),
        reverse=True,
    )
    shortlist = pool[: max(MAX_PER_PR * 2, 20)]
    model_reviews = review_batch_with_models(shortlist)

    added_entries: list[tuple[dict, dict]] = []
    skipped_by_ai: list[tuple[str, str]] = []

    for c in shortlist:
        if len(added_entries) >= MAX_PER_PR:
            break
        repo = c["repo"]
        review = model_reviews.get(repo.lower())
        if review is not None and review.get("approve") is False:
            skipped_by_ai.append((repo, "Filtered out as non-game / tool / unsupported platform"))
            continue

        # Always re-verify live GitHub release assets so every PR entry is guaranteed downloadable.
        mac_asset, ios_asset, all_assets = verify_live_assets(repo)
        if not mac_asset and not ios_asset:
            continue

        console = (
            normalize_console((review or {}).get("console"))
            or normalize_console(c.get("console"))
            or "Other"
        )
        name = ((review or {}).get("name") or c.get("displayName") or clean_repo_title(repo)).strip()
        game = ((review or {}).get("game") or c.get("game") or name).strip()
        status = ((review or {}).get("status") or "Beta").strip()
        if status not in ("Playable", "Beta", "Alpha", "Pre-alpha"):
            status = "Beta"
        notes = ((review or {}).get("notes") or c.get("summary") or c.get("description") or f"Native port of {game}.").strip()
        if BLOCKED_RE.search(f"{name} {game} {notes}"):
            continue

        default_label, default_exts = CONSOLE_INPUT_DEFAULTS.get(console, ("Original Game Files", []))
        input_label = ((review or {}).get("inputLabel") or default_label).strip()

        mac_specs = []
        if mac_asset:
            mac_specs.append({
                "kind": "release",
                "repo": repo,
                "asset": pattern_for_asset(mac_asset, all_assets, "mac"),
                "note": "Pre-built macOS release from GitHub.",
            })
        ios_specs = []
        if ios_asset:
            ios_specs.append({
                "kind": "release",
                "repo": repo,
                "asset": pattern_for_asset(ios_asset, all_assets, "ios"),
                "note": "Pre-built iOS IPA from GitHub. Sign with Sideloadly or AltStore.",
            })

        port_id = make_port_id(repo, existing_ids)
        existing_ids.add(port_id)
        entry = {
            "id": port_id,
            "name": name,
            "game": game,
            "console": console,
            "status": status,
            "mac": mac_specs,
            "ios": ios_specs,
            "notes": notes,
            "input": {
                "label": input_label,
                "extensions": default_exts,
                "placement": "appAsks",
                "note": "Supply your own legally owned copy of the game.",
            },
        }
        ports.append(entry)
        added_entries.append((entry, {"stars": c.get("stars", 0), "macAsset": mac_asset, "iosAsset": ios_asset, "repo": repo}))

    if added_entries or fixed_assets:
        PORTS_JSON.write_text(json.dumps(ports, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Build clean PR description markdown for 15-second review
    lines: list[str] = []
    lines.append("## Automated Recomp Hub Curation")
    lines.append("")
    if added_entries:
        lines.append(f"### New Ports ({len(added_entries)})")
        lines.append("")
        lines.append("| Port | Game | Console | ★ | Downloads Verified | Repo |")
        lines.append("|---|---|---|---:|---|---|")
        for entry, meta in added_entries:
            dl_parts = []
            if meta["macAsset"]:
                dl_parts.append(f"Mac: `{meta['macAsset']}`")
            if meta["iosAsset"]:
                dl_parts.append(f"iOS: `{meta['iosAsset']}`")
            repo = meta["repo"]
            lines.append(
                f"| **{entry['name']}** | {entry['game']} | {entry['console']} | {meta['stars']} | {'<br>'.join(dl_parts)} | [{repo}](https://github.com/{repo}) |"
            )
        lines.append("")

    if fixed_assets:
        lines.append(f"### Broken Asset Pattern Fixes ({len(fixed_assets)})")
        lines.append("")
        lines.append("| Port | Platform | Matched Asset | New Regex |")
        lines.append("|---|---|---|---|")
        for f in fixed_assets:
            lines.append(f"| **{f['name']}** | {f['platform']} | `{f['matchedAsset']}` | `{f['newPattern']}` |")
        lines.append("")

    if unfixed_assets:
        lines.append(f"### Catalog Ports Needing Manual Check ({len(unfixed_assets)})")
        lines.append("")
        for u in unfixed_assets[:10]:
            lines.append(f"- **{u.get('name')}** ({u.get('platform')}, `{u.get('repo')}`): `{u.get('reason')}`")
        lines.append("")

    if skipped_by_ai:
        lines.append(f"<details><summary>Skipped {len(skipped_by_ai)} non-port candidates</summary>\n")
        for repo, reason in skipped_by_ai:
            lines.append(f"- `{repo}` — {reason}")
        lines.append("\n</details>\n")

    lines.append("---")
    lines.append(
        "**How to review:** Click **Merge** to publish these ports immediately to all Sessionist Direct users (no app update needed). "
        "To permanently reject a repo, remove it from this PR and add `owner/repo` to `recomp-hub/rejected.json` (`skipCuration` to keep it in Discover, or `blocked` to hide it everywhere)."
    )

    PR_BODY_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"CURATED_COUNT={len(added_entries)}")
    print(f"FIX_COUNT={len(fixed_assets)}")
    print(f"UNFIXED_COUNT={len(unfixed_assets)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
