---
name: local-mac-reminders
description: Read and manage Apple Reminders with list and status filters. Use for task capture and completion.
user-invocable: true
---

Manage Apple Reminders.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac reminders list` `mac reminders create` `mac reminders complete` `mac reminders delete`

## Rules
- Resolve due dates to absolute values before creating.
- Confirm before deleting; completing is preferred over deleting for finished work.
