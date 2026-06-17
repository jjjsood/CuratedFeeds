from curated_feeds.config import settings
from curated_feeds.services import profile_store


def test_profile_store_reads_and_writes_known_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "profile_dir", str(tmp_path))

    profile_store.write_profile("reader-profile", "hello")

    assert profile_store.read_profile("reader-profile") == "hello"


def test_profile_store_rejects_unknown_profile():
    try:
        profile_store.profile_path("../secret")
    except KeyError:
        return

    raise AssertionError("unknown profile name should be rejected")
