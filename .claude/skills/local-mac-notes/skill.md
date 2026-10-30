---
name: local-mac-notes
description: Read and manage Apple Notes. Use for listing, reading, adding, editing, or deleting notes.
user-invocable: true
---

Work with Apple Notes.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac notes list` `mac notes read` `mac notes folders` `mac notes add` `mac notes update` `mac notes delete`

## Rules
- Edit with `mac notes update` (by id) instead of delete-and-recreate: `--mode replace` swaps the content below the title (the title is kept unless `--title` is given), `--mode append` adds to the end. The body (`--body`) is HTML, as in `mac notes add`. A password-locked note cannot be edited.
- Confirm before `mac notes delete`.
- For anything that belongs in the knowledge base, prefer the vault skill — Notes is for Apple-native captures.
