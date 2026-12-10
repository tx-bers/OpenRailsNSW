# 🚆 OpenRailsNSW

[![Version](https://img.shields.io/badge/version-0.7.0--alpha-orange?style=flat-square)](https://github.com/tx-bers/OpenRailsNSW)
[![Status](https://img.shields.io/badge/status-alpha-orange?style=flat-square)](#project-status)
[![GitHub stars](https://img.shields.io/github/stars/tx-bers/OpenRailsNSW?style=flat-square&logo=github)](https://github.com/tx-bers/OpenRailsNSW/stargazers)
[![Forks](https://img.shields.io/github/forks/tx-bers/OpenRailsNSW?style=flat-square&logo=github)](https://github.com/tx-bers/OpenRailsNSW/forks)
[![Website](https://img.shields.io/badge/website-live-2ea44f?style=flat-square&logo=googlechrome&logoColor=white)](https://krsrv.tail416182.ts.net/)
[![Website visitors](https://img.shields.io/endpoint?url=https%3A%2F%2Fkrsrv.tail416182.ts.net%2Fapi%2Fstats%2Fbadge&style=flat-square)](https://krsrv.tail416182.ts.net/)
[![Last commit](https://img.shields.io/github/last-commit/tx-bers/OpenRailsNSW?style=flat-square&logo=git)](https://github.com/tx-bers/OpenRailsNSW/commits/main)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#technology)

**An independent live Sydney rail network tracking project.**

OpenRailsNSW is a railway tracking platform with a live web map and a native Android app for Sydney Trains vehicle positions.

🌐 **Live website:** https://krsrv.tail416182.ts.net/

![OpenRailsNSW live map](docs/screenshot.jpg)

## Features

- Live Sydney Trains vehicle positions
- Interactive map using OpenStreetMap
- Vehicle information and tracking
- Train set and carriage information where available
- Multi-select fleet filter with live running counts
- Station pages: upcoming trains with delays and platforms, service alerts, platforms, accessibility and lines
- Rare-train spotting: Empty, rare, heritage, scrap transfers and more show on the map and upcoming platforms
- Station search and map markers
- Train tracking with the scheduled route line, origin and destination
- Age-coloured last-report times with optional AI approximations
- Heritage and rare-event ticker with AI-summarised popups and source links
- Review-before-publish event submissions from Telegram `/heritage`
- Dark/light themes, accent colours and banner preferences saved per device
- Settings page with bring-your-own AI provider and UX theme choices
- Public API for accessing vehicle data, events and site statistics
- Native Android app with a MapLibre map, searchable train list and service details ([Android setup](OpenRailsNSW/README.md))

support? want to help? come to our discord: https://discord.gg/NsRDu8BF

## Project status

**Alpha 0.7.0** — early but usable. The live map, station pages, alerts and
rare-train spotting all work. Track a train to draw its scheduled route, see how
fresh its last report is, and ask your own AI provider for an approximation when
it goes quiet. Heritage and rare-event banners with AI summaries are included,
with a settings page, bring-your-own AI keys and Telegram-only event moderation.
Expect rough edges and breaking changes while the project is in alpha.

## Changelog

Latest release: **0.7.0-alpha** (10 December 2026)

- Heritage banner moves into the desktop sidebar; mobile keeps its top strip
- Sidebar expands to half the screen or collapses to a narrow rail
- Train menu with run number, type, destination, speed and a **more info** action
- Tracked-train panel with scheduled route line, origin and destination
- Last-tracked age colours and AI approximations after five quiet minutes
- `/api/journey` for route geometry and `/api/ai/ask` for visitor-keyed AI replies

See [CHANGELOG.md](CHANGELOG.md) for the full release history.


# ToDo list for ORNSW

## KEYS
- ☑️ = done
- ❔️ = unsure
- ❌️ = canceled/delayed
- 🔶️ = semi working
- ❎️ = to be added

### 
- ☑️Add tracking api for base map
	- using tfnsw api or other third party to display trains on the map.
- 🔶️Station info
	- Station details include arrivals, lines, accessibility, optional amenities, and active trackwork alerts; amenity coverage depends on the configured dataset.
- ☑️Fleets
	- Main fleets were added, unknown runs will attempt to pull from other sources.
- ☑️Car count
	- show how many carriages are available on the vehicle/consist
- ☑️Rare trains notification
	- either by push notification, or a banner at the top of the screen
	- done: heritage and rare events scroll in a top banner and open a summary popup.
- 🔶️Pull rare trains from various sources
	- Rare trains will be pulled from various sources (discord, facebook, etc.)
	- started: links can be submitted from Telegram and summarised by AI.
- 🔶️Add selection for "favourite train sets" in a banner
	- Android lets users select favourite sets and shows an in-app banner plus optional local notifications while the app is active. It does not notify in the background.
- 🔶️Add freight trains
	- Freight classification is heuristic and the optional third-party tracker can provide positions; completeness depends on configured feeds.
- 🔶️Add maintenance center areas
	- Toggleable depot overlays are available, but bundled depot polygons are approximate illustrations.
- 🔶️Add level crossings
	- The map supports tappable crossing markers and approximate nearest-train ETAs when `LEVEL_CROSSINGS_GEOJSON` supplies an inventory; no authoritative inventory is bundled.
- 🔶️Add Predicted routes for some runs (example from fmc to enfield to Sydenham and exiting)
	- A dashed illustrative FMC–Enfield–Sydenham–Port Botany route is available; it is not surveyed track geometry.
- ☑️Add different map styles
	- Android offers OSM Standard, Light, Dark, and Railway infrastructure styles/overlays.
- 🔶️Mobile app
	- A native Android MVP is available in [`OpenRailsNSW/`](OpenRailsNSW/README.md); contributions and testing on real devices are welcome.
- ☑️Train speeds
	- Uses GTFS-Realtime speed when available, otherwise estimates speed between successive positions.
- 🔶️Predicted times
	- trains that dont show time passing stations will use math to display an approximate time it passes stations, level crossings or custom spots
- 🔶️custom markers around rail corridors
	- Long-press to submit community viewpoints with coordinates, notes, direction and an optional photo URL; submissions are public and rate-limited.
- ☑️Track work info
	- Station details include matching active TfNSW alerts and a trackwork subset.
- 🔶️Aproxximate from stations /  in stations or depots
	- Station and nearby depot pass times are approximate estimates; passing side/track is not inferred.
- 🔶️Tracking time out counter, reasons
	- Stale trains show elapsed time and a heuristic reason; there is no AI-generated diagnosis.
- ☑️Ui theming
	- add custom themes to the app (material 3, liquid glass, custom themes or colors,
	- started: dark/light themes, four accent colours and reduced-motion options. The UX theme picker lists Standard plus CityRail and Material 3 as coming soon.
- 🔶️Run history
	- SQLite stores one position per vehicle per minute for seven days; Android provides a basic run playback slider. Station history is API-only.
- ☑️Add heritage events
	- show up coming heritage events in a banner, and include times available inside of the stations.
	- done: scrolling banner, AI summary popup with a More info link, and Telegram submissions.
- 🔶️add cloud sync
	- Opt-in token-based sync stores favourite sets, bookmarked stations, spots and theme settings; it is not tied to Google accounts or email.



### Known limitations

- The timetable may take a few seconds to load when the service starts
- Some non-revenue trips have no realtime tracking updates and may not appear.
- For now, some rails, or trains may not track. Because its either private, no tracking onboard or in the rail area
- The Android app requires a deployment with the new API routes for overlays, stations, history, spots and sync. Crossing/amenity data is optional and is not bundled.

## Technology

- Python
- Flask
- Gunicorn
- SQLite (visitor analytics and heritage events)
- JavaScript
- Leaflet
- Kotlin and MapLibre Native (Android)
- OpenStreetMap
- Transport for NSW GTFS Realtime
- Ollama, with optional Gemini/Groq/OpenRouter fallback, for event summaries

## API

OpenRailsNSW provides several endpoints:

| Endpoint | Description |
|---|---|
| `/api/vehicles` | Live vehicle positions |
| `/api/status` | Feed status and current version |
| `/api/stations` | List of stations |
| `/api/stations/<id>` | Station info, upcoming trains and alerts |
| `/api/corridors` | Approximate depot and freight-corridor GeoJSON overlays |
| `/api/history/train/<run>` | Seven-day sampled run history |
| `/api/history/station/<id>` | Seven-day sampled positions near a station |
| `/api/spots` | List or submit community railfan spots |
| `/api/sync` | Opt-in token-based preference sync |
| `/api/stats` | Website visitors, views and today's totals |
| `/api/stats/badge` | shields.io badge data for the visitor counter |
| `/api/events` | Published heritage and rare events for the banner |
| `/api/events/admin` | Draft, published and archived events (admin token) |
| `/api/key/test` | Check a Transport for NSW API key without storing it |
| `/api/ai/test` | Test a visitor-supplied AI provider key and model |
| `/api/info` | Project information |

See [API.md](API.md) for documentation.

## Settings and AI keys

The settings page (`/settings`) stores preferences per browser: dark/light/auto theme, accent
colour, ticker options, reduced motion and the UX theme choice. Standard is active; CityRail
and Material 3 are visible as **Coming soon** buttons.

Visitors can also connect their own AI provider (OpenAI, Gemini, OpenRouter or a custom
OpenAI-compatible endpoint) with a model and API key. The key stays in browser storage and is
only sent to the server for an optional connection test. It is never written to the database
or logs. Event summaries on the server still use the keys in `.env`.

## Heritage events

Published events drive a scrolling banner at the top of the map. Clicking an event opens a
summary popup over a blurred backdrop with a **More info** link to the original article.

Event moderation is **Telegram-only**; no admin controls or tokens are exposed on the website.
The admin API also refuses requests that arrive through the public Funnel, so it can only be
used from the server itself. The existing bot has a `/heritage` command (or the Heritage event
menu button). Send a link, review the AI draft, then tap Publish or Discard. The bot is a
separate service from the web app and can be run on its own.

Event summaries use a local Ollama model first, then Gemini, Groq or OpenRouter when keys
are configured. Drafts are stored in `data/events.db`; nothing appears on the map until it
is published.

Server settings for this feature:

| Variable | Purpose |
|---|---|
| `EVENTS_ADMIN_TOKEN` | Long random token for admin and submission endpoints |
| `EVENTS_DB` | Optional path to the events database |
| `OLLAMA_URL`, `OLLAMA_MODEL` | Local summariser |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | Optional cloud fallbacks |

The Telegram bot also needs `OPENRAILS_URL` and `OPENRAILS_ADMIN_TOKEN` in its own `.env`.


## Contributing

Contributions are welcome!

1. Fork this repository.
2. Create a new branch.
3. Make your changes.
4. Submit a Pull Request.

See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Project Documentation

- [API Documentation](API.md)
- [Changelog](CHANGELOG.md)
- [Contribution Guidelines](CONTRIBUTING.md)
- [AI Project Information](llms.txt)

## Data Source

Live railway information is sourced from Transport for NSW GTFS Realtime services.

OpenRailsNSW is an independent project and is not affiliated with Transport for NSW.

## Licence

Check the repository's licence file for permitted use and redistribution.



<sup><sub>yes this is vibe coded lmao</sub></sup>



