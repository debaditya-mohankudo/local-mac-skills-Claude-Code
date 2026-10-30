---
name: local-mac-mail
description: Read, search, compose, and manage Apple Mail across configured accounts. Use for checking or acting on email.
user-invocable: true
---

Read and manage email via Apple Mail.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac mail read` `mac mail get` `mac mail search` `mac mail list_mailboxes` `mac mail list_drafts`
`mac mail compose` `mac mail delete` `mac mail move` `mac mail add_local_mailbox`

## Accounts
Account keys come from `MAIL_ACCOUNTS` in `.env` (`key:uuid:address` triples).
`local` means "On My Mac" mailboxes. If nothing is configured the CLI returns a
named error — set `MAIL_ACCOUNTS`, do not hardcode addresses.

## Rules
- `mac mail delete` moves to Trash but is still destructive — confirm first, and list what will go.
- Prefer `mac mail search` over reading a whole mailbox.
- Summarise; never dump raw message bodies into the response.
