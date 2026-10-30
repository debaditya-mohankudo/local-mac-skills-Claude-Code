---
name: local-mac-sleep
description: Sleep the Mac now, on a timer, or via a wind-down sequence. Use for end-of-day and timed sleep.
user-invocable: true
---

Put the Mac to sleep.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac system sleep_now` `mac system sleep_in` `mac system sleep_cancel` `mac system sleep_status`
`mac system sleep_winddown`

## Rules
- Confirm before `mac system sleep_now` — unsaved work is lost without warning.
- After scheduling, state the time it will fire and how to cancel.
- Check `mac system sleep_status` before scheduling a second timer.
