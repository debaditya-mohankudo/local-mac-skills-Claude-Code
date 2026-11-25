"""Vault full-text search over the live index (~/.claude/vault_index.sqlite).

The TurboVec semantic stack (index_vault, query_vault, smart_search, index_file,
unindexed_files, remove_section, contains_section, index_status) was removed
2026-11-25: it was keyed to the old iCloud vault_index.sqlite, which no longer
exists. The live index is maintained by the claude-hooks reindex hook.
"""

import sqlite3

from config import config as cfg


def handle_fts_vault(query: str, limit: int = 10, folder: str = "") -> str:
    """Fast full-text keyword search over vault sections (no embeddings needed, always available).

    Args:
        query:  Keywords to search for.
        limit:  Max results to return (default 10).
        folder: Optional vault-relative folder prefix to restrict search
                (e.g. "Documentation/passive_learning_coding").
    """
    db = cfg.vault_live_index_db
    if not db.exists():
        return "Live vault index not found at ~/.claude/vault_index.sqlite"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    sql = """
        SELECT s.path, s.heading, snippet(fts, 1, '[', ']', '...', 20) AS snippet
        FROM fts JOIN sections s ON fts.rowid = s.id
        WHERE fts MATCH ?"""
    params: list = [query]
    if folder:
        sql += " AND s.path LIKE ?"
        params.append(f"{folder.rstrip('/')}%")
    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)
    rows = con.execute(sql, params).fetchall()
    con.close()

    if not rows:
        return []

    return "\n\n".join(f"**{file}** — {section}\n{snip}" for file, section, snip in rows)
