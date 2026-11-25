# Search architecture and schema documented in vault:
# Documentation/Tools/VAULT_SECTION_INDEX.md
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

from config import config as cfg
from tool_hooks import Refused

VAULT_NAME          = cfg.vault_name
VAULT_PATH          = cfg.vault_path


def _inside_vault(fp: Path, arg: str) -> Path:
    # pathlib drops VAULT_PATH when the argument is absolute, and `..` or a
    # symlinked folder can walk out of it, so the check is on the resolved path.
    root = VAULT_PATH.resolve()
    resolved = fp.resolve()
    if resolved != root and root not in resolved.parents:
        raise Refused(f"Refused: {arg!r} resolves outside the vault")
    return fp


def _vault_path(path: str) -> Path:
    p = path if path.endswith(".md") else path + ".md"
    return _inside_vault(VAULT_PATH / p, path)


def _vault_dir(folder: str) -> Path:
    return _inside_vault(VAULT_PATH / folder, folder) if folder else VAULT_PATH


def _strip_code_blocks(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm_block = text[3:end].strip()
    body = text[end + 4:]
    meta: dict = {}
    for line in fm_block.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    return meta, body


def handle_read(path: str) -> str:
    """Read a note from the vault."""
    fp = _vault_path(path)
    if not fp.exists():
        raise FileNotFoundError(f"Note not found: {path}")
    return fp.read_text()


def handle_write(path: str, content: str) -> str:
    """Create or overwrite a vault note."""
    fp = _vault_path(path)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(content)
    return f"✓ Written: {path}"


def handle_append(path: str, content: str) -> str:
    """Append content to an existing vault note."""
    fp = _vault_path(path)
    if not fp.exists():
        raise FileNotFoundError(f"Note not found: {path}")
    fp.write_text(fp.read_text() + "\n" + content)
    return f"✓ Appended to: {path}"


def handle_delete(path: str) -> str:
    """Delete a vault note."""
    fp = _vault_path(path)
    if not fp.exists():
        raise FileNotFoundError(f"Note not found: {path}")
    fp.unlink()
    return f"✓ Deleted: {path}"


def handle_move(path: str, to: str) -> str:
    """Move or rename a vault note."""
    src = _vault_path(path)
    dst = _vault_path(to)
    if not src.exists():
        raise FileNotFoundError(f"Note not found: {path}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    return f"✓ Moved: {path} → {to}"


def handle_list(path: str = "") -> str:
    """List .md files in the vault or a specific folder."""
    files = sorted(str(f.relative_to(VAULT_PATH)) for f in VAULT_PATH.rglob("*.md")
                   if not any(p.startswith(".") for p in f.parts))
    return "\n".join(f for f in files if not path or f.startswith(path))



def handle_links(path: str) -> str:
    """List all outgoing [[wikilinks]] from a vault note."""
    fp = _vault_path(path)
    text = _strip_code_blocks(fp.read_text(errors="ignore"))
    links = re.findall(r"\[\[([^\]|#]+)", text)
    return "\n".join(sorted(set(links))) if links else []


def handle_backlinks(path: str) -> str:
    """Find all notes that link to a given vault note."""
    target = re.escape(Path(path).stem)
    pattern = re.compile(r"\[\[" + target + r"[\]|#]", re.IGNORECASE)
    matches = []
    for fp in VAULT_PATH.rglob("*.md"):
        if any(p.startswith(".") for p in fp.parts):
            continue
        text = _strip_code_blocks(fp.read_text(errors="ignore"))
        if pattern.search(text):
            matches.append(str(fp.relative_to(VAULT_PATH)))
    return "\n".join(sorted(matches)) if matches else []


def handle_daily_read() -> str:
    """Read today's daily summary note (Daily/YYYY-MM-DD_summary.md)."""
    today = date.today().strftime("%Y-%m-%d")
    fp = VAULT_PATH / "Daily" / f"{today}_summary.md"
    return fp.read_text() if fp.exists() else f"No daily summary for {today}."


def handle_outline(path: str) -> str:
    """Show the heading tree for a vault note."""
    fp = _vault_path(path)
    text = _strip_code_blocks(fp.read_text(errors="ignore"))
    headings = [l.rstrip() for l in text.splitlines() if l.startswith("#")]
    return "\n".join(headings) if headings else []


def handle_tags(path: str = "") -> str:
    """List tags in the vault or for a specific note."""
    counts: dict[str, int] = {}
    files_to_scan = [_vault_path(path)] if path else list(VAULT_PATH.rglob("*.md"))
    inline_re = re.compile(r"^tags:\s*\[([^\]]+)\]", re.MULTILINE)
    block_re = re.compile(r"^tags:\s*\n((?:\s*-\s*.+\n?)+)", re.MULTILINE)
    item_re = re.compile(r"-\s*(.+)")
    hashtag_re = re.compile(r"(?<!\[)#([\w/]+)")
    for fp in files_to_scan:
        if not fp.exists():
            continue
        text = fp.read_text(errors="ignore")
        meta, body = _parse_frontmatter(text)
        tags: list[str] = []
        fm_slice = text[:text.find("\n---", 3) + 4] if text.startswith("---") else ""
        for m in inline_re.finditer(fm_slice):
            tags += [t.strip() for t in m.group(1).split(",")]
        for m in block_re.finditer(fm_slice):
            tags += [item_re.search(l).group(1).strip() for l in m.group(1).splitlines() if item_re.search(l)]
        tags += hashtag_re.findall(_strip_code_blocks(body))
        for tag in tags:
            tag = tag.strip()
            if tag:
                counts[tag] = counts.get(tag, 0) + 1
    return "\n".join(f"{t}: {c}" for t, c in sorted(counts.items(), key=lambda x: -x[1]))


def handle_tasks(scope: str = "all") -> str:
    """List incomplete tasks. scope: 'all', 'daily', or a note path."""
    task_re = re.compile(r"- \[ \] (.+)")
    results = []
    if scope == "daily":
        today = date.today().strftime("%Y-%m-%d")
        files = [VAULT_PATH / "Daily" / f"{today}_summary.md"]
    elif scope == "all":
        files = [f for f in VAULT_PATH.rglob("*.md") if not any(p.startswith(".") for p in f.parts)]
    else:
        files = [_vault_path(scope)]
    for fp in files:
        if not fp.exists():
            continue
        for m in task_re.finditer(fp.read_text(errors="ignore")):
            results.append(f"[{fp.relative_to(VAULT_PATH)}] {m.group(1)}")
    return "\n".join(results) if results else []


def handle_stats() -> str:
    """Get total note count for the vault."""
    all_files = [f for f in VAULT_PATH.rglob("*.md") if not any(p.startswith(".") for p in f.parts)]
    return f"Vault: {VAULT_NAME}\nTotal notes: {len(all_files)}"


def _fts_query(terms: str) -> str:
    """Convert a plain search string to an FTS5 query.

    Wraps each whitespace-separated token in double-quotes so special chars
    are treated literally, then joins with AND so all terms must match.
    """
    tokens = terms.strip().split()
    return " AND ".join(f'"{t}"' for t in tokens) if tokens else '""'


def _live_db() -> sqlite3.Connection | None:
    """Read-only connection to the live index (~/.claude/vault_index.sqlite), or None if absent."""
    db = cfg.vault_live_index_db
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True) if db.exists() else None


_LIVE_INDEX_MISSING = "Live vault index not found at ~/.claude/vault_index.sqlite. Run: uv run python -m src.tools.vault_index (in claude-hooks)"


def handle_section_search(query: str, tag: str = "", folder: str = "", limit: int = 20) -> str:
    """Search vault sections by keyword (heading or body), frontmatter tag, or folder path.

    Reads the live index (~/.claude/vault_index.sqlite; sections + fts + tags tables).

    Args:
        query:  Keyword matched against section headings and bodies (FTS5). Pass "" to list all.
        tag:    Filter to notes carrying this exact tag.
        folder: Filter by vault folder path (partial LIKE match).
        limit:  Max results to return (default 20).
    """
    conn = _live_db()
    if not conn:
        return _LIVE_INDEX_MISSING

    where, params = [], []
    sql = "SELECT s.path, s.heading, s.level FROM sections s"
    if query:
        sql = "SELECT s.path, s.heading, s.level FROM fts JOIN sections s ON s.id = fts.rowid"
        where.append("fts MATCH ?")
        params.append(_fts_query(query))
    if tag:
        where.append("s.path IN (SELECT path FROM tags WHERE LOWER(tag) = LOWER(?))")
        params.append(tag.lstrip("#"))
    if folder:
        where.append("LOWER(s.path) LIKE LOWER(?)")
        params.append(f"%{folder}%")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY " + ("rank, " if query else "") + "s.path, s.id LIMIT ?"
    params.append(limit)

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as e:
        return f"Search error (try rebuilding index): {e}"
    finally:
        conn.close()

    if not rows:
        return []

    lines = []
    current_file = None
    for file, heading, level in rows:
        if file != current_file:
            lines.append(f"\n{file}")
            current_file = file
        indent = "  " * max(level - 1, 0)
        lines.append(f"  {indent}{'#' * level if level else '(preamble)'} {heading or ''}".rstrip())
    lines.append(f"\n({len(rows)} results)")
    return "\n".join(lines).strip()


def handle_tags_search(query: str = "", limit: int = 30) -> str:
    """List vault tags with file counts, optionally filtered by partial name.

    Args:
        query: Partial tag name to filter (e.g. "raga", "indipop"). Pass "" to list all tags.
        limit: Max tags to return, sorted by count descending (default 30).
    """
    # Reads the live index (~/.claude/vault_index.sqlite), not the stale iCloud copy removed 2026-11-25.
    conn = _live_db()
    if not conn:
        return _LIVE_INDEX_MISSING

    cur = conn.cursor()
    if query:
        cur.execute(
            "SELECT tag, COUNT(*) AS n FROM tags WHERE LOWER(tag) LIKE LOWER(?) GROUP BY tag ORDER BY n DESC LIMIT ?",
            (f"%{query}%", limit),
        )
    else:
        cur.execute("SELECT tag, COUNT(*) AS n FROM tags GROUP BY tag ORDER BY n DESC LIMIT ?", (limit,))
    rows = cur.fetchall()
    conn.close()

    if not rows:
        suffix = f' matching "{query}"' if query else ""
        return []

    query_suffix = f' matching "{query}"' if query else ""
    lines = [f"Tags{query_suffix} ({len(rows)} shown):\n"]
    for tag, count in rows:
        lines.append(f"  #{tag} — {count} {'file' if count == 1 else 'files'}")
    return "\n".join(lines)


def handle_filename_search(query: str, folder: str = "") -> str:
    """Search vault file names (stems) for a keyword — fast, no file reads.

    Args:
        query:  Keyword to match against the file name (case-insensitive).
        folder: Optional subfolder to restrict search (e.g. "Astrology").
    """
    query_lower = query.lower()
    search_root = _vault_dir(folder)
    matches = [
        str(fp.relative_to(VAULT_PATH))
        for fp in sorted(search_root.rglob("*.md"))
        if not any(p.startswith(".") for p in fp.parts)
        and query_lower in fp.stem.lower()
    ]
    if not matches:
        return []
    return "\n".join(matches) + f"\n\n({len(matches)} file{'s' if len(matches) != 1 else ''} found)"


def handle_folder_search(tag: str, limit: int = 20) -> str:
    """Find vault folders by inferred content tag.

    Searches the folders index — tags derived from path segments and the
    predominant topics found in files within each folder.

    Args:
        tag:   Topic tag to search for (partial match, e.g. "astrology", "market_intel").
        limit: Max folders to return (default 20).
    """
    conn = _live_db()
    if not conn:
        return _LIVE_INDEX_MISSING
    # A folder's tags are the union of its notes' tags (folder = the note's directory).
    per_folder: dict[str, set[str]] = {}
    for path, t in conn.execute("SELECT path, tag FROM tags"):
        per_folder.setdefault(os.path.dirname(path) or ".", set()).add(t)
    conn.close()

    needle = tag.lower()
    hits = sorted((f, sorted(ts)) for f, ts in per_folder.items() if any(needle in t.lower() for t in ts))[:limit]
    if not hits:
        return []

    lines = [f"Folders matching '{tag}':\n"]
    for folder, folder_tags in hits:
        lines.append(f"  {folder}")
        lines.append(f"    tags: {', '.join(folder_tags)}\n")
    return "\n".join(lines).strip()


VAULT_LOG_SCRIPT = Path(os.environ.get(
    "MAC_VAULT_LOG_SCRIPT",
    # cli-graph owns the log since 2026-11-25 (task:371976dd); it was stock-tracker-mcp's scripts/.
    Path.home() / "workspace" / "cli-graph" / "mac" / "vault_file_log.py"))


def handle_recent(days: int = 1, kind: str = "both", since: str = "") -> list:
    """Vault files created, edited or read today or in the last N days, from the vault's file log. kind: created, edited, both, read or all. Run `mac vault_log scan` first to see changes made since the last scan."""
    if kind not in ("created", "edited", "both", "read", "all"):
        raise Refused(f"Refused: kind {kind!r} is not created, edited, both, read or all")
    if not VAULT_LOG_SCRIPT.is_file():
        raise Refused(f"vault file log script not found: {VAULT_LOG_SCRIPT} (set MAC_VAULT_LOG_SCRIPT)")
    args = ["--days", str(days), "--kind", kind] + (["--since", since] if since else [])
    proc = subprocess.run([sys.executable, "-I", str(VAULT_LOG_SCRIPT), "--json", "recent", *args],
                          capture_output=True, text=True)
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])["rows"]
    except (IndexError, KeyError, json.JSONDecodeError):
        raise Refused("vault_file_log gave no result: " + " | ".join(proc.stderr.strip().splitlines()[-3:]))
