"""Is a container image pinned? (pure, no Azure calls)

An image that uses the `latest` tag, or no tag at all (which means `latest`), can change under a running app: the
next revision, scale-out or restart may pull different code than the one that was tested. A digest
(`repo@sha256:...`) or an explicit version tag (`repo:1.4.2`) is pinned enough for acapilot to stay quiet.
"""
from __future__ import annotations

LATEST, UNTAGGED = "latest", "untagged"

LABELS = {
    LATEST: "uses the :latest tag",
    UNTAGGED: "has no tag (Azure pulls :latest)",
}


def pin_issue(image: str | None) -> str:
    """'' when pinned (digest or explicit tag) or unknown; LATEST or UNTAGGED otherwise."""
    image = (image or "").strip()
    if not image or image == "-":
        return ""
    if "@" in image:                 # repo@sha256:... is pinned by content, whatever the tag says
        return ""
    last = image.rsplit("/", 1)[-1]  # a registry port (host:5000/repo) is in an earlier segment
    _, sep, tag = last.rpartition(":")
    if not sep:
        return UNTAGGED
    return LATEST if tag.strip().lower() == "latest" else ""


def unpinned(images: list[str | None]) -> list[tuple[str, str]]:
    """(image, issue) for every image in the list that is not pinned, in order, without duplicates."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for image in images:
        issue = pin_issue(image)
        if issue and image not in seen:
            seen.add(str(image))
            out.append((str(image), issue))
    return out
