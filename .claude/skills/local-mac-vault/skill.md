---
name: local-mac-vault
description: Unified Obsidian vault interface — read, write, search, tasks, links, tags, sessions. Use for all vault work.
user-invocable: true
---

Unified vault interface. Supersedes the older session-summarise skill.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
Read/write: `mac vault read` `mac vault write` `mac vault append` `mac vault move` `mac vault delete`
Discover:   `mac vault list` `mac vault outline` `mac vault stats` `mac vault tags` `mac vault tasks`
Links:      `mac vault links` `mac vault backlinks`
Search:     `mac vault section_search` `mac vault folder_search` `mac vault tags_search`
            `mac vault filename_search` `mac vault_rag smart_search` (hybrid FTS + semantic)
Daily:      `mac vault daily_read`

## Rules
- `mac vault_rag smart_search` is the one-shot search — prefer it over chaining narrower searches.
- Scratch work goes in `Tmp/` only, never `/tmp/`, and is cleaned up after.
- Delete via the tool, never a shell `rm`.
- Confirm before `mac vault delete`.

## Naming
`ALL_CAPS.md` for reference, `YYYY-MM-DD_summary.md` for daily captures,
`Project_Name.md` for projects, `skill-name.md` under `Skills/`.
