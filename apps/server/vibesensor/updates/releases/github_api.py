"""GitHub Releases REST API: the records and client both release fetchers use."""

from __future__ import annotations

from dataclasses import dataclass

import msgspec

from vibesensor.updates.http_client import read_json_response

__all__ = ["GitHubApiClient", "GitHubAsset", "GitHubRelease"]

GITHUB_USER_AGENT = "VibeSensor-Updater"


class GitHubAsset(msgspec.Struct, kw_only=True, frozen=True):
    name: str
    url: str
    digest: str | None = None  # null for assets uploaded before GitHub computed them


class GitHubRelease(msgspec.Struct, kw_only=True, frozen=True):
    tag_name: str
    draft: bool
    prerelease: bool
    assets: list[GitHubAsset]


@dataclass(frozen=True, slots=True)
class GitHubApiClient:
    """Reads GitHub's release API, with *token* when there is one."""

    token: str = ""
    context: str = "github"

    def api_headers(self, *, accept: str = "application/vnd.github+json") -> dict[str, str]:
        headers = {"Accept": accept, "User-Agent": GITHUB_USER_AGENT}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def asset_headers(self) -> dict[str, str]:
        """Headers that make an asset URL answer the file instead of its JSON record."""
        return self.api_headers(accept="application/octet-stream")

    def get_typed_json[T](self, url: str, *, response_type: type[T]) -> T:
        """GET *url* and decode the JSON response into *response_type*."""
        payload: T = read_json_response(
            url,
            response_type=response_type,
            headers=self.api_headers(),
            timeout_s=30,
            context=self.context,
            require_https=True,
        )
        return payload

    def list_releases(self, repo: str) -> list[GitHubRelease]:
        """The latest releases of *repo* (``owner/name``), newest first."""
        return self.get_typed_json(
            f"{_releases_url(repo)}?per_page=50", response_type=list[GitHubRelease]
        )

    def release_by_tag(self, repo: str, tag: str) -> GitHubRelease:
        return self.get_typed_json(f"{_releases_url(repo)}/tags/{tag}", response_type=GitHubRelease)


def _releases_url(repo: str) -> str:
    owner, name = repo.split("/", 1)
    return f"https://api.github.com/repos/{owner}/{name}/releases"
