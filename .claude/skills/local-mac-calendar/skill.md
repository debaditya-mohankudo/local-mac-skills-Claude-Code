---
name: local-mac-calendar
description: Read, create, and delete Apple Calendar events. Use for scheduling questions or calendar changes.
user-invocable: true
---

Manage Apple Calendar.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac calendar list_events` `mac calendar get_events_by_date` `mac calendar get_upcoming_events`
`mac calendar add_event` `mac calendar delete_event` `mac calendar get_noise_summary`

## Rules
- Confirm before `mac calendar delete_event` — deletions are not recoverable from here.
- Resolve relative dates ("next Tuesday") to absolute dates before calling, and state the resolved date back.
- Timezone is IST unless the user says otherwise.
