---
name: local-mac-vpn
description: Check, connect, disconnect, or temporarily pause the VPN. Use for VPN state changes.
user-invocable: true
---

Manage the VPN.

## Tools
Run through Bash as `mac <area> <verb>` (JSON output; `--help` lists the arguments).
`mac vpn status` `mac vpn connect` `mac vpn disconnect` `mac vpn pause`

## Rules
- Check `mac vpn status` before and after any change and report the actual state.
- `mac vpn pause` takes a duration and auto-reconnects — prefer it over a bare disconnect,
  which is easy to forget to undo.
