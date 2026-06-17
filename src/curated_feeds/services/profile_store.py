from pathlib import Path

from curated_feeds.config import settings


PROFILE_FILES = {
    "reader-profile": "reader_profile.md",
    "topics": "topics.md",
}


def _profile_dir() -> Path:
    return Path(settings.profile_dir)


def profile_path(name: str) -> Path:
    filename = PROFILE_FILES.get(name)
    if filename is None:
        raise KeyError(name)
    return _profile_dir() / filename


def read_profile(name: str) -> str:
    return profile_path(name).read_text(encoding="utf-8")


def write_profile(name: str, content: str) -> str:
    path = profile_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return content


def read_reader_profile() -> str:
    return read_profile("reader-profile")


def read_topics() -> str:
    return read_profile("topics")
