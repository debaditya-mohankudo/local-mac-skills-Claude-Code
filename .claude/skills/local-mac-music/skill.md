---
name: local-mac-music
description: Control Music.app playback, volume, playlists, and track search. Use for local music control.
user-invocable: true
---

Control Music.app.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac music play` `mac music pause` `mac music next` `mac music previous` `mac music now_playing`
`mac music volume` `mac music search_play` `mac music list_playlists` `mac music play_playlist`
`mac music play_track` `mac music list_tracks`

## Rules
- This is Music.app, not Spotify — use `/local-mac-spotify` for that.
- Check `mac music now_playing` before reporting what is playing; do not assume.
