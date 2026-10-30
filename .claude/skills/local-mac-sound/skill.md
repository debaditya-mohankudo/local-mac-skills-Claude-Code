---
name: local-mac-sound
description: Switch audio output device, set volume, mute and unmute. Use for audio routing on macOS.
user-invocable: true
---

Control CoreAudio output.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac sound list_devices` `mac sound get_output` `mac sound set_output`
`mac sound get_volume` `mac sound set_volume` `mac sound mute` `mac sound unmute`

## Rules
- List devices before switching — device names change as hardware connects.
- Report the device actually selected afterwards; a set can silently no-op if the device vanished.
