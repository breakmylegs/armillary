# Armillary

<img src="brand/armillary.svg" width="72" alt="Armillary logo">

Armillary is a self-hosted game library for your own PCs and handhelds: games kept compressed on a NAS or server,
unpacked on request, and installed to your devices over the network, much as a store launcher does.

## What it does
- **Library at rest, compressed:** each game is one `tar.zst` archive with a small JSON description. An install unpacks
  it into a cache (kept 24 hours after its last use) and syncs the files to the device, resuming after any break.
- **Devices:** Linux, Windows and Mac apps (one Go code base) and a Decky Loader plugin for SteamOS handhelds. Devices
  pair with one-time codes; only token hashes are stored.
- **Push installs** from the web page to any paired device that is switched on, peer-to-peer installs between devices,
  pause, resume and cancel, install options (location, Steam shortcut, Proton, desktop and menu entries, bundled saves).
- **Bring games in** from a device: the app finds games installed outside Steam and sends them to the server in
  resumable chunks; the server checks and compresses them.
- **Emulated games:** EmuDeck ROMs installed into the right system folder with a Steam shortcut to the launcher.
- **Store pages:** details, pictures and screenshots from IGDB, and ratings and reviews: critic and player scores from
  IGDB, the Steam players' verdict with excerpts and links, and the Metacritic score through RAWG (with a link back to
  RAWG, as its terms ask). Metacritic itself is never scraped.
- **Get games:** look a game up, and Armillary searches your indexers through Prowlarr, scores the releases by plain
  rules (name match, no patches, DLC alone or console builds, trusted groups and seeders up), sends a clear winner to
  qBittorrent or SABnzbd, and copies the finished download into your games folder. Anything less clear waits for an admin.
- **Steam artwork:** capsule, wide capsule, hero, logo and icon on Steam shortcuts (SteamGridDB when a key is set).

## Running the server
1. `cd server`, copy `docker-compose.example.yml` to `docker-compose.yml` and set the paths.
2. Put IGDB credentials (a Twitch client id and secret, one per line) in `data/secrets/igdb.cred`. Optional:
   `data/secrets/rawg.key` for Metacritic scores, `data/secrets/steamgriddb.key` for Steam artwork.
3. `docker compose up -d --build`, then put it behind your sign-in proxy (see the comments in the Compose file).

## Building the apps
- Desktop apps: `cd client && go build -ldflags "-X main.defaultServer=https://games.example.org" .`
  (set `GOOS` and `GOARCH` for Windows and Mac).
- Decky plugin: `cd decky && npm ci && npm run build`, then zip it with `main.py` and `plugin.json`.

## Licence
AGPL-3.0-or-later. See `LICENSE`.
