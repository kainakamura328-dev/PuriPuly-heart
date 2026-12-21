from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol


CLOUDFLARE_ACCOUNT_ID_KEY = "cloudflare_workers_ai_account_id"
CLOUDFLARE_API_TOKEN_KEY = "cloudflare_workers_ai_api_token"
_ACCOUNT_ID_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")


class CloudflareCredentialStore(Protocol):
    """The existing synchronous project SecretStore interface."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...

    def delete(self, key: str) -> None: ...


@dataclass(frozen=True, slots=True, repr=False)
class CloudflareCredentials:
    account_id: str
    api_token: str = field(repr=False)

    def __post_init__(self) -> None:
        account_id = self.account_id.strip()
        api_token = self.api_token.strip()
        if not _ACCOUNT_ID_PATTERN.fullmatch(account_id):
            raise ValueError("Cloudflare Account ID must be exactly 32 hexadecimal characters.")
        if not api_token:
            raise ValueError("Cloudflare API Token must not be empty.")
        object.__setattr__(self, "account_id", account_id)
        object.__setattr__(self, "api_token", api_token)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(account_id={self.account_id!r}, api_token=<redacted>)"


def save_cloudflare_credentials(
    store: CloudflareCredentialStore,
    *,
    account_id: str,
    api_token: str,
) -> None:
    """Save values submitted by the app's Cloudflare settings form.

    The API token is written only to the existing SecretStore (OS keyring or
    encrypted-file backend); it is never added to ordinary settings JSON.
    """
    credentials = CloudflareCredentials(account_id=account_id, api_token=api_token)
    store.set(CLOUDFLARE_ACCOUNT_ID_KEY, credentials.account_id)
    store.set(CLOUDFLARE_API_TOKEN_KEY, credentials.api_token)


def load_cloudflare_credentials(
    store: CloudflareCredentialStore,
) -> CloudflareCredentials | None:
    account_id = store.get(CLOUDFLARE_ACCOUNT_ID_KEY)
    api_token = store.get(CLOUDFLARE_API_TOKEN_KEY)
    if not account_id and not api_token:
        return None
    if not account_id or not api_token:
        raise ValueError("Cloudflare Account ID and API Token must both be configured.")
    return CloudflareCredentials(account_id=account_id, api_token=api_token)


def clear_cloudflare_credentials(store: CloudflareCredentialStore) -> None:
    store.delete(CLOUDFLARE_ACCOUNT_ID_KEY)
    store.delete(CLOUDFLARE_API_TOKEN_KEY)


__all__ = [
    "CLOUDFLARE_ACCOUNT_ID_KEY",
    "CLOUDFLARE_API_TOKEN_KEY",
    "CloudflareCredentials",
    "clear_cloudflare_credentials",
    "load_cloudflare_credentials",
    "save_cloudflare_credentials",
]
