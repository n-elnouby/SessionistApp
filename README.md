<p align="center">
  <img src="direct/img/icon.png" alt="Sessionist icon" width="88" height="88">
</p>

<h1 align="center">Sessionist for Mac — Direct Edition</h1>

<p align="center">
  <strong>The unsandboxed macOS companion to Sessionist — with the Recomp Hub, Windows/Wine &amp; emulator launching, and automatic tracking.</strong>
</p>

<p align="center">
  <a href="https://github.com/n-elnouby/SessionistApp/releases/latest"><strong>Download Latest DMG</strong></a>
  &nbsp;&middot;&nbsp;
  <a href="https://n-elnouby.github.io/SessionistApp/direct/">Direct Edition Web Page</a>
  &nbsp;&middot;&nbsp;
  <a href="https://n-elnouby.github.io/SessionistApp/">Official Website (App Store)</a>
  &nbsp;&middot;&nbsp;
  <a href="https://apps.apple.com/app/id6758464286">App Store</a>
</p>

---

Sessionist is available in two official builds:

- **App Store Edition** — The standard version for **iPhone, iPad, and Mac**, sandboxed and reviewed by Apple ([official website](https://n-elnouby.github.io/SessionistApp/) · [App Store](https://apps.apple.com/app/id6758464286)).
- **Mac Direct Edition (this page)** — Distributed outside the Mac App Store as a **notarized Universal DMG** (`Sessionist-Direct.dmg`) so it can include unsandboxed Mac power features: the **Recomp Hub** (community native ports &amp; static recompilations), **Windows (Wine / CrossOver / DXMT / D3DMetal)** launching, **Discord Rich Presence**, and global controller Home-button support.

Both editions sync seamlessly with your iPhone and iPad through your private **Apple iCloud** library.

---

## App Store vs. Direct Edition

| Feature | App Store (iPhone, iPad &amp; Mac) | Mac Direct (`Sessionist-Direct.dmg`) |
| --- | :---: | :---: |
| Playtime tracking, Live Activity, Quick Log &amp; Steam Sync (deduplicated) | Yes | Yes |
| Private iCloud library sync (shared across all devices) | Yes | Yes |
| Covers library layout, Trophies (3D cases) &amp; Activity streaks | Yes | Yes |
| Couch Mode (full-screen controller UI + auto-pause Home menu) | Yes | Yes |
| Playtime per Platform &amp; **How It Runs on This Mac** (FPS, 1% lows, patch deltas) | Yes | Yes |
| Discover, Wishlist, 12-month Price History &amp; Sale Widgets | Yes | Yes |
| Library Import (HowLongToBeat, Grouvee, Backloggd, Steam, any CSV) | Yes | Yes |
| **Recomp Hub (Native Ports &amp; Static Recompilations)** | — | **Yes** |
| **"Ready on this Mac?" (5-point hardware &amp; disc check) + Overnight Rebuilds** | — | **Yes** |
| **Windows launching &amp; tracking (Wine, CrossOver, DXMT, D3DMetal, DXVK)** | — | **Yes** |
| **Emulator auto-detection &amp; per-mode FPS separation** | — | **Yes** |
| **Discord Rich Presence** | — | **Yes** |
| **Global HID controller Home-button fallback** | — | **Yes** |
| **Built-in GitHub Releases auto-updater** | App Store Updates | **Yes** |

---

## Recomp Hub — Native Apple Silicon Ports

The **Recomp Hub** brings together open-source native ports and static recompilations for classic consoles and PC (Nintendo 64, GameCube, PlayStation, PlayStation 2, Xbox 360, and PC) in one place.

<p align="center">
  <img src="direct/img/direct-hub.jpg" alt="Sessionist Direct Recomp Hub showing Installed ports, updates banner, overnight rebuilds, and Browse Ports catalog" width="900">
</p>

- **Browse &amp; Install in one place:** Download pre-built macOS releases from each project's official GitHub Releases, or run automated source builds for ports that compile locally.
- **Update banners with release notes:** See when a port ships a new release (e.g., smoother frame pacing or crash fixes) right at the top of the Hub.
- **Overnight source-port rebuilds:** Optionally rebuild installed source ports while your Mac is idle and review a morning summary of what was updated.
- **Clean navigation:** Move smoothly between the catalog and port pages with the `< Browse Ports` Back button (`⌘[`).

### "Ready on this Mac?" Pre-Flight Check

Before you install or build a port, Sessionist checks five things automatically: **Apple Silicon chip**, **macOS version**, **free disk space**, **graphics support**, and **your game files**.

<p align="center">
  <img src="direct/img/direct-port-detail.jpg" alt="Port detail page showing Back button, Ready on this Mac 5 of 5 checklist, and install controls" width="900">
</p>

> **Bring your own game files**
>
> Sessionist Direct **never** downloads, hosts, or distributes copyrighted game files, ROMs, ISOs, or console firmware. Every port in the Recomp Hub uses open-source engine or recompiler projects from their upstream authors and requires legal copies of games you already own.

---

## How It Runs on This Mac — Separated by Execution Mode

Sessionist records per-session average FPS, 1% lows, render resolution, frame-time timelines, and before/after patch comparisons — and keeps every execution mode strictly separated so your numbers stay trustworthy:

- **macOS Native** — Native App Store, Steam, GOG, and Epic Mac builds
- **Native Port** — Community static recompilations and source ports from the Recomp Hub
- **Windows (Wine)** — Games run via Wine, CrossOver, DXMT, D3DMetal, or DXVK
- **Emulator** — Retro and console emulators detected locally
- **GeForce NOW &amp; Moonlight** — Cloud and local streams are tracked separately and **never** mixed into Apple Silicon hardware benchmarks

<p align="center">
  <img src="direct/img/mac-how-it-runs.jpg" alt="Mac game detail showing Time by Platform and How It Runs on This Mac FPS chart and chip comparison" width="900">
</p>

---

## Couch Mode &amp; Controller Home Menu

Connect a DualSense, Xbox, or MFi controller for a full-screen 10-foot dashboard with **Play**, **Store**, **Trophies**, and **Activity** tabs, live FPS and execution-mode badges, and a controller Home menu that **automatically pauses your session timer** while open so menu time is never counted.

<p align="center">
  <img src="direct/img/mac-couch.jpg" alt="Mac Couch Mode showing full-screen dashboard with Play, Store, Trophies, Activity tabs and performance badge" width="900">
</p>

---

## Installation

1. Download **`Sessionist-Direct.dmg`** from the [latest GitHub Release](https://github.com/n-elnouby/SessionistApp/releases/latest) *(macOS 14+, Universal, Apple-notarized)*.
2. Open the disk image and drag **Sessionist.app** into your **Applications** folder (replacing any older version).
3. Launch **Sessionist** from Applications and confirm the standard macOS prompt for apps downloaded outside the App Store.
4. **iCloud Sync:** Sign in with the same Apple ID on your Mac and iPhone/iPad with iCloud turned on — your library, sessions, wishlist, and live timer sync automatically. (**Settings &rarr; Sync Status** shows the last sync and includes a **Repair** option.)
5. **Updates:** Sessionist Direct checks GitHub Releases automatically — or choose **Sessionist &rarr; Check for Updates…** in the menu bar to update in place.

### Requirements

- **macOS 14.0 Sonoma or later** (Universal binary; Apple Silicon recommended for Recomp Hub ports)
- For source-built ports: Xcode Command Line Tools (`xcode-select --install`) and Homebrew where noted on the port's detail card

---

## Privacy

Sessionist Direct follows the same zero-account, zero-tracking architecture as the App Store edition ([Privacy Policy](https://n-elnouby.github.io/SessionistApp/privacy.html) · [Support](https://n-elnouby.github.io/SessionistApp/support.html)):

- No accounts, no analytics SDKs, no advertising.
- Your game library stays in your private Apple iCloud container.
- Community game lengths, Steam Sync, Discord Rich Presence, and anonymous Mac FPS sharing are all **opt-in and off by default** (and streamed sessions are never uploaded to Mac chip benchmarks).

---

*Looking for the official App Store version for iPhone, iPad, and Mac? Visit the [official website](https://n-elnouby.github.io/SessionistApp/) or download it on the [App Store](https://apps.apple.com/app/id6758464286).*
