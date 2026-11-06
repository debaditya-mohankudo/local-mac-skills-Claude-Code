"""The vault index records which embedding model built it (task:bbfa7264).

Vectors from two models are not comparable, so an index built by another
model, or one saved before the tag existed, must load as "not built".
"""
import json
from types import SimpleNamespace

import numpy as np
import turbovec

import tools.vault_rag as vault_rag


def _point_index_at(tmp_path, monkeypatch):
    tvim = tmp_path / "vault_rag.tvim"
    monkeypatch.setattr(vault_rag, "cfg", SimpleNamespace(vault_rag_tvim=tvim))  # real config is frozen
    monkeypatch.setattr(vault_rag, "_META_PATH", tvim.with_suffix(".meta.json"))
    return vault_rag._META_PATH


def _tiny_index():
    index = turbovec.IdMapIndex()
    vecs = np.eye(2, 384, dtype=np.float32)
    index.add_with_ids(vecs, np.array([1, 2], dtype=np.uint64))
    index.prepare()
    return index, {"1": {"file": "a.md", "section": "A", "tags": ""},
                   "2": {"file": "b.md", "section": "B", "tags": ""}}


def test_index_saved_by_this_model_loads(tmp_path, monkeypatch):
    _point_index_at(tmp_path, monkeypatch)
    vault_rag._save_index(*_tiny_index())
    index, meta = vault_rag._load_index()
    assert len(index) == 2
    assert set(meta) == {"1", "2"}  # the model tag is not handed to callers


def test_index_from_another_model_reads_as_not_built(tmp_path, monkeypatch):
    meta_path = _point_index_at(tmp_path, monkeypatch)
    vault_rag._save_index(*_tiny_index())
    meta = json.loads(meta_path.read_text())
    meta[vault_rag._MODEL_KEY] = "nomic-embed-text"
    meta_path.write_text(json.dumps(meta))
    assert vault_rag._load_index() == (None, None)


def test_untagged_index_reads_as_not_built(tmp_path, monkeypatch):
    meta_path = _point_index_at(tmp_path, monkeypatch)
    vault_rag._save_index(*_tiny_index())
    meta = json.loads(meta_path.read_text())
    del meta[vault_rag._MODEL_KEY]
    meta_path.write_text(json.dumps(meta))
    assert vault_rag._load_index() == (None, None)
