import sys
from types import SimpleNamespace

import pytest

import src.embeddings as embeddings


@pytest.mark.parametrize(
    ("setting", "expected_local_only"),
    [(None, True), ("false", True), ("0", True), ("true", False), ("1", False), ("yes", False)],
)
def test_fastembed_download_requires_explicit_opt_in(monkeypatch, tmp_path, setting, expected_local_only):
    captured = {}

    class FakeTextEmbedding:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=FakeTextEmbedding))
    monkeypatch.setattr(embeddings, "FASTEMBED_CACHE_DIR", str(tmp_path / "cache"))
    if setting is None:
        monkeypatch.delenv("FASTEMBED_ALLOW_MODEL_DOWNLOAD", raising=False)
    else:
        monkeypatch.setenv("FASTEMBED_ALLOW_MODEL_DOWNLOAD", setting)

    embeddings.FastEmbedClient()
    assert captured["local_files_only"] is expected_local_only
    assert captured["cache_dir"] == str(tmp_path / "cache")
