"""Secrets (api_hash, Telethon session) in the OS credential store.

On Windows, keyring uses Windows Credential Manager (encrypted with the user's
Windows login via DPAPI). Nothing secret is written to the app folder.
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger("tgb.secrets")

SERVICE = "OwnerIT Telegram Broadcast"
API_HASH = "api_hash"
SESSION = "telethon_session"
_CHUNK = 1000  # Credential Manager limits blob size; split long values defensively


class SecretStoreError(RuntimeError):
    pass


class SecretStore:
    def __init__(self, backend=None, service: str = SERVICE):
        if backend is None:
            import keyring
            backend = keyring.get_keyring()
            name = type(backend).__name__
            if "fail" in name.lower() or "null" in name.lower():
                raise SecretStoreError(
                    "No secure credential store is available on this computer "
                    f"(keyring backend: {name}). On Windows this should be Credential Manager.")
        self._kr = backend
        self.service = service

    def set(self, key: str, value: str) -> None:
        self.delete(key)
        parts = [value[i:i + _CHUNK] for i in range(0, len(value), _CHUNK)] or [""]
        for i, part in enumerate(parts):
            self._kr.set_password(self.service, f"{key}#{i}", part)
        self._kr.set_password(self.service, f"{key}#n", str(len(parts)))

    def get(self, key: str) -> Optional[str]:
        try:
            n = self._kr.get_password(self.service, f"{key}#n")
        except Exception as e:
            log.error("credential store read failed: %s", type(e).__name__)
            return None
        if not n:
            return None
        parts = []
        for i in range(int(n)):
            p = self._kr.get_password(self.service, f"{key}#{i}")
            if p is None:
                return None
            parts.append(p)
        return "".join(parts)

    def delete(self, key: str) -> None:
        try:
            n = self._kr.get_password(self.service, f"{key}#n")
        except Exception:
            n = None
        if not n:
            return
        for i in range(int(n)):
            try:
                self._kr.delete_password(self.service, f"{key}#{i}")
            except Exception:
                pass
        try:
            self._kr.delete_password(self.service, f"{key}#n")
        except Exception:
            pass


class MemoryKeyring:
    """In-memory backend for tests."""

    def __init__(self):
        self.d = {}

    def set_password(self, s, u, p):
        self.d[(s, u)] = p

    def get_password(self, s, u):
        return self.d.get((s, u))

    def delete_password(self, s, u):
        self.d.pop((s, u), None)
