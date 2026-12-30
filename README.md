# What this fork adds to Otaku

Everything here sits on top of Goldenfreddy0703/Otaku `main` as of 26 December 2026 (including #546). Each feature is one commit, so you can take the ones you like and leave the rest. The commits are in an order in which each one works with those before it.

## Works on its own

These apply directly to `main`.

| Commit | What it does | Setting (default) |
|---|---|---|
| **Fixes** 912eb0d | Addresses with accented letters work. An id that isn't known is left out instead of being passed on as "None". Titles without a background get Simkl's | – |
| **Faster plugin calls** cb80262 | No subprocess per request, SSL contexts and database connections are reused, slow score lookups wait until the list is shown | – |
| **Windows fade out evenly** b0764d5 | A closed window can't stay on the screen any more. The AuraMOD Skip Intro window, whose XML was broken, opens again | – |
| **Watchlists** 822d7ec | Kodi knows when a show was added and last watched. AniList rows show new episodes like MyAnimeList's. Only animation studios count as studio | – |
| **Changes made elsewhere** 884c4a6 | Lists refresh when you change something on the website. Checks AniList every 30 s, others every 2 min, stops after 3 min without input | Check for Watchlist Changes Automatically (on) |
| **Release per show, SeaDex auto select** 84489d6 | This is #545, with some later polish to the window | SeaDex: auto select release (on, acts only while SeaDex is on) |

## Builds on others

| Commit | What it does | Needs | Setting (default) |
|---|---|---|---|
| **TorBox keeps torrents** 242f2a8 | A played torrent stays in the account, so other episodes and fresh links need one quick request | Release per show | Auto delete (off) |
| **Play Next** a1cbf28 | The next episode's sources are searched and its link fetched while the current one plays. After the episode a bar offers it, like JellyCon; the dialog is still there | Faster calls, Release per show, TorBox | Search for the next episode (on), style: bar (default) or dialog |
| **Sound and subtitles per show** 7adfd0e | Choose another language or other subtitles once, and the next episodes start with them | Play Next and what it needs | Remember Sound and Subtitles per Show (on) |
| **Adult titles** 9fe6b03 | A setting hides them everywhere. Otherwise they get descriptions, and a search by title when no episodes are known | Fixes, Faster calls, Watchlists, Release per show | Hide Adult Titles (off) |
| **Episode details** d1fb95e | Missing titles, descriptions and pictures come from AniZip | Adult titles and what it needs | – |
| **Banners** 1d90baa | More banners per show, taking turns, or a different one per episode | Adult titles and what it needs | Cycle Banners (on, 5), Different Banner for Every Episode (on) |
| **Week calendar** 62afbf6 | The shows on your watchlists by day and week, plus a list for home screen rows | Banners and what it needs | – |
| **Trailers behind the menu** 6af892f | The selected title's trailer plays in the background after a few seconds, in skins that show the playing video there | Banners, Play Next, Changes made elsewhere and what they need | Play Trailers in the Background of Widgets (off) |

## Only for skins

**Pages for titles** (423cb66) gives a skin what it needs to draw its own page for a title: scores, reviews, cast, related titles, artwork, and the next episode to watch. I made it for my skin; other skins can use it, too. It needs most of the above.

## Separate

**Sukebei** (4fae492) as a provider for adult titles, off by default. It is the last commit and nothing depends on it.

## Good to know

- "Needs" was checked by leaving commits out one at a time until one no longer applied or something it uses was missing. Commits often add texts at the same place in `strings.po`, so git may report a conflict there: keep both sides.
- The whole set was tried on Kodi 21.2. The single steps were only checked for missing code, not each played through.
- Tell me which ones you'd like and I'll open a PR for each.

---

# 📺 Otaku Repository

[![Kodi version](https://img.shields.io/badge/Kodi%2020+/21-blue?style=for-the-badge)](https://kodi.tv/)
[![License: GPL3](https://img.shields.io/badge/License-GPL3-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/GPL-3.0)

This is a **fork of the original Kaito addon** made by **SwagOtaku**.  
⚠️ **All credit goes to SwagOtaku for the original work.**  

---

## 📌 Requirements

- **Kodi 20 Nexus or later** (this addon does **not** support Kodi 19 or earlier).

---

## 🔧 Installation & Updates

You can install this addon via the repository to enable **automatic updates**.  
_Note: Some updates may require rebuilding the database._

### 📥 Install via Repository (Recommended)
1. **Download repository**: [repository.otaku.zip](https://github.com/Goldenfreddy0703/repository.otaku/blob/master/repository.otaku-1.0.zip?raw=true)
2. **Install via Kodi File Manager**:
   - Add this source: `https://goldenfreddy0703.github.io/repository.otaku`
3. Install the repository and get automatic updates.

### 🛠️ Manual Installation (Not Recommended)
_Only use this if absolutely necessary. Future updates should be installed via the repository._

1. **Install dependencies in order**:
   - [Context Menu Addon](https://github.com/Goldenfreddy0703/repository.otaku/raw/master/repo/zips/context.otaku/context.otaku-1.0.29.zip)
   - [Otaku Addon](https://github.com/Goldenfreddy0703/repository.otaku/raw/master/repo/zips/plugin.video.otaku/plugin.video.otaku-5.2.45.zip)

2. **Clear Cache & Rebuild Database**  
   _After each update, it is recommended to clear the cache and rebuild the database to ensure all changes take effect._

---

## 🛠 Troubleshooting

Having issues? Check out these resources:

- 📖 [Otaku Wiki](https://github.com/Goldenfreddy0703/Otaku/wiki)  
- 💬 **Need Help?** Feel free to contact me via **Discord** or **Keybase** (details below).

---

## ✅ Todo List (Optional Features)

- 🔹 **Accounts:** Add **EasyNews** Debrid Provider
- 🔹 **Accounts:** Add **OffCloud** Debrid Provider

---

## 🤝 Help Wanted!  

I am very clueless on this project currently cause this addon was made by SwagOtaku who has done a very great job creating this addon. Be aware that this is a community-driven project, so feel free to submit PRs yourself to improve the code and/or help others with support on the issues etc. If you're willing to really participate in the development, please contact me so I can give you write access to the repo. I will do my best to maintain the project for SwagOtaku. Thanks for understanding!

---

## 📬 Contact

- **💬 Discord (maintainer, [avanbraeckel](https://github.com/avanbraeckel)):** hoyeezus  
- **💬 Discord (Goldenfreddy0703):** The Steampunk Owl#3126  
- **🔑 Keybase:** [Goldenfreddy0703](https://keybase.io/goldenfreddy0703)
- **🐛 Bug Reports & Troubleshooting:** [Github Issues](https://github.com/Goldenfreddy0703/Otaku/issues)
- **🌐 Join the Addons4Kodi Discord for Otaku Support:** https://discord.gg/SqX7buB

---

## ⚠️ Disclaimer

Otaku is and always will be free and open-source. None of its code and resources may be sold or redistributed for any commercial purposes. This addon and its developers DO NOT host, create, or distribute any of the content displayed in the addon; it simply scrapes ad-financed public websites. It is the responsibility of the user to ensure that they are following all applicable laws and regulations in their country. This addon and its developers are not in any way affiliated with Team Kodi or any of the sites and providers used in the addon.

---

## 📜 License

Otaku is licensed under the **GPL-3.0 License**.  
🔗 Read more: [GPL-3.0 License](https://opensource.org/licenses/GPL-3.0)  

---
