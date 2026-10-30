---
name: local-mac-time
description: Get the current time, set alarms, and run countdown timers. Use for time queries and reminders-by-sound.
user-invocable: true
---

Time, alarms, and timers.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac time now` `mac time alarm` `mac time wait` `mac time play_sound`

## Rules
- Timezone is IST unless stated otherwise.
- `mac time wait` blocks — use it for short countdowns, not long waits.
