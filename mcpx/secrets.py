"""mcpx.secrets: OS Keychain / Credential Manager secret storage and runtime resolution."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mcpx.exceptions import McpxError
from mcpx.paths import get_config_dir

KEYCHAIN_PREFIX = "keychain://"
_SERVICE_NAME = "mcpx"
_CRED_PREFIX = "mcpx:"


def make_secret_ref(slug: str, key: str) -> str:
    """Create canonical keychain secret reference URI."""
    return f"{KEYCHAIN_PREFIX}{slug.strip().lower()}/{key.strip()}"


def is_secret_ref(value: Any) -> bool:
    """Return True if value is a keychain secret reference URI."""
    return isinstance(value, str) and value.startswith(KEYCHAIN_PREFIX)


def parse_secret_ref(value: str) -> Optional[Tuple[str, str]]:
    """Parse 'keychain://<slug>/<key>' (or 'keychain://mcpx/<slug>/<key>') into (slug, key)."""
    if not is_secret_ref(value):
        return None
    rest = value[len(KEYCHAIN_PREFIX):].strip("/")
    if rest.startswith("mcpx/"):
        rest = rest[len("mcpx/"):]
    if "/" not in rest:
        return None
    slug, key = rest.split("/", 1)
    slug = slug.strip().lower()
    key = key.strip()
    if not slug or not key:
        return None
    return (slug, key)


def mask_secret(value: str) -> str:
    """Mask secret value safely for terminal output."""
    if is_secret_ref(value):
        return value
    if not value:
        return "****"
    if len(value) <= 6:
        return "****"
    return f"{value[:3]}****{value[-2:]}"


class BaseSecretBackend(ABC):
    """Abstract interface for OS keychain / credential backends."""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        ...

    @abstractmethod
    def set_secret(self, account: str, value: str) -> None:
        ...

    @abstractmethod
    def get_secret(self, account: str) -> Optional[str]:
        ...

    @abstractmethod
    def delete_secret(self, account: str) -> bool:
        ...

    @abstractmethod
    def list_accounts(self) -> List[str]:
        ...


class FileSecretBackend(BaseSecretBackend):
    """Permission-restricted local JSON secret store (fallback / test isolation)."""

    def __init__(self, secrets_file: Optional[Path] = None):
        self._secrets_file = secrets_file

    @property
    def backend_name(self) -> str:
        return "file-store (0600)"

    def _get_path(self) -> Path:
        if self._secrets_file is not None:
            return self._secrets_file.resolve()
        if custom := os.environ.get("MCPX_SECRETS_FILE"):
            return Path(custom).expanduser().resolve()
        return (get_config_dir() / ".secrets.json").resolve()

    def _load_data(self) -> Dict[str, str]:
        path = self._get_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
        return {}

    def _save_data(self, data: Dict[str, str]) -> None:
        path = self._get_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(data, indent=2) + "\n"
        fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix="secrets_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            if os.name == "posix":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            if os.name == "posix":
                os.chmod(path, 0o600)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
            raise

    def set_secret(self, account: str, value: str) -> None:
        data = self._load_data()
        data[account] = value
        self._save_data(data)

    def get_secret(self, account: str) -> Optional[str]:
        return self._load_data().get(account)

    def delete_secret(self, account: str) -> bool:
        data = self._load_data()
        if account in data:
            del data[account]
            self._save_data(data)
            return True
        return False

    def list_accounts(self) -> List[str]:
        return sorted(self._load_data().keys())


class MemorySecretBackend(BaseSecretBackend):
    """In-memory ephemeral secret store for testing."""

    def __init__(self) -> None:
        self._store: Dict[str, str] = {}

    @property
    def backend_name(self) -> str:
        return "memory"

    def set_secret(self, account: str, value: str) -> None:
        self._store[account] = value

    def get_secret(self, account: str) -> Optional[str]:
        return self._store.get(account)

    def delete_secret(self, account: str) -> bool:
        return self._store.pop(account, None) is not None

    def list_accounts(self) -> List[str]:
        return sorted(self._store.keys())


class WindowsCredentialBackend(BaseSecretBackend):
    """Windows Credential Manager backend via advapi32.dll ctypes."""

    def __init__(self, target_prefix: str = _CRED_PREFIX):
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._target_prefix = target_prefix

        class FILETIME(ctypes.Structure):
            _fields_ = [
                ("dwLowDateTime", wintypes.DWORD),
                ("dwHighDateTime", wintypes.DWORD),
            ]

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self._CREDENTIALW = CREDENTIALW
        self._PCREDENTIALW = ctypes.POINTER(CREDENTIALW)

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CredWriteW.argtypes = [self._PCREDENTIALW, wintypes.DWORD]
        advapi32.CredWriteW.restype = wintypes.BOOL

        advapi32.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(self._PCREDENTIALW),
        ]
        advapi32.CredReadW.restype = wintypes.BOOL

        advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        advapi32.CredDeleteW.restype = wintypes.BOOL

        advapi32.CredEnumerateW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(ctypes.POINTER(self._PCREDENTIALW)),
        ]
        advapi32.CredEnumerateW.restype = wintypes.BOOL

        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None

        self._advapi32 = advapi32

    @property
    def backend_name(self) -> str:
        return "Windows Credential Manager"

    def _target(self, account: str) -> str:
        return f"{self._target_prefix}{account}"

    def set_secret(self, account: str, value: str) -> None:
        ctypes = self._ctypes
        blob = value.encode("utf-16-le")
        blob_buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob) if blob else None

        cred = self._CREDENTIALW()
        cred.Flags = 0
        cred.Type = 1  # CRED_TYPE_GENERIC
        cred.TargetName = self._target(account)
        cred.Comment = "mcpx managed MCP secret"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(blob_buf, ctypes.POINTER(ctypes.c_ubyte)) if blob_buf else None
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE
        cred.AttributeCount = 0
        cred.Attributes = None
        cred.TargetAlias = None
        cred.UserName = account

        ok = self._advapi32.CredWriteW(ctypes.byref(cred), 0)
        if not ok:
            err = ctypes.get_last_error()
            raise McpxError(
                f"Failed to store secret '{account}' in Windows Credential Manager (WinError {err}).",
                title="Keychain Error",
            )

    def get_secret(self, account: str) -> Optional[str]:
        ctypes = self._ctypes
        p_cred = self._PCREDENTIALW()
        ok = self._advapi32.CredReadW(self._target(account), 1, 0, ctypes.byref(p_cred))
        if not ok:
            return None
        try:
            cred = p_cred.contents
            if cred.CredentialBlobSize == 0 or not cred.CredentialBlob:
                return ""
            raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
            return raw.decode("utf-16-le")
        finally:
            self._advapi32.CredFree(p_cred)

    def delete_secret(self, account: str) -> bool:
        ok = self._advapi32.CredDeleteW(self._target(account), 1, 0)
        return bool(ok)

    def list_accounts(self) -> List[str]:
        ctypes = self._ctypes
        from ctypes import wintypes

        count = wintypes.DWORD(0)
        p_creds = ctypes.POINTER(self._PCREDENTIALW)()
        ok = self._advapi32.CredEnumerateW(f"{self._target_prefix}*", 0, ctypes.byref(count), ctypes.byref(p_creds))
        if not ok:
            return []
        try:
            accounts: List[str] = []
            for i in range(count.value):
                tname = p_creds[i].contents.TargetName or ""
                if tname.startswith(self._target_prefix):
                    accounts.append(tname[len(self._target_prefix):])
            return sorted(accounts)
        finally:
            self._advapi32.CredFree(p_creds)


class MacOSKeychainBackend(BaseSecretBackend):
    """macOS Keychain backend using /usr/bin/security."""

    def __init__(self, service: str = _SERVICE_NAME):
        self._service = service

    @property
    def backend_name(self) -> str:
        return "macOS Keychain"

    def set_secret(self, account: str, value: str) -> None:
        res = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", self._service, "-a", account, "-w", value],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise McpxError(
                f"Failed to store secret in macOS Keychain: {res.stderr.strip()}",
                title="Keychain Error",
            )

    def get_secret(self, account: str) -> Optional[str]:
        res = subprocess.run(
            ["security", "find-generic-password", "-s", self._service, "-a", account, "-w"],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            return None
        return res.stdout.rstrip("\r\n")

    def delete_secret(self, account: str) -> bool:
        res = subprocess.run(
            ["security", "delete-generic-password", "-s", self._service, "-a", account],
            capture_output=True,
            text=True,
        )
        return res.returncode == 0

    def list_accounts(self) -> List[str]:
        res = subprocess.run(["security", "dump-keychain"], capture_output=True, text=True)
        if res.returncode != 0:
            return []
        accounts: List[str] = []
        current_acct: Optional[str] = None
        matched_service = False
        for line in res.stdout.splitlines():
            s = line.strip()
            if s.startswith("class:"):
                if matched_service and current_acct:
                    accounts.append(current_acct)
                current_acct = None
                matched_service = False
            elif '"acct"<blob>=' in s:
                current_acct = s.split("=", 1)[1].strip().strip('"')
            elif '"svce"<blob>=' in s:
                svce = s.split("=", 1)[1].strip().strip('"')
                if svce == self._service:
                    matched_service = True
        if matched_service and current_acct:
            accounts.append(current_acct)
        return sorted(set(accounts))


class LinuxSecretServiceBackend(BaseSecretBackend):
    """Linux SecretService (libsecret / GNOME Keyring / KWallet) backend via secret-tool."""

    def __init__(self, service: str = _SERVICE_NAME):
        self._service = service

    @property
    def backend_name(self) -> str:
        return "Linux SecretService (secret-tool)"

    @staticmethod
    def is_available() -> bool:
        if not shutil.which("secret-tool"):
            return False
        return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))

    def set_secret(self, account: str, value: str) -> None:
        res = subprocess.run(
            [
                "secret-tool",
                "store",
                f"--label=mcpx: {account}",
                "service",
                self._service,
                "account",
                account,
            ],
            input=value,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise McpxError(
                f"Failed to store secret in Linux SecretService: {res.stderr.strip()}",
                title="Keychain Error",
            )

    def get_secret(self, account: str) -> Optional[str]:
        res = subprocess.run(
            ["secret-tool", "lookup", "service", self._service, "account", account],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            return None
        return res.stdout.rstrip("\r\n")

    def delete_secret(self, account: str) -> bool:
        res = subprocess.run(
            ["secret-tool", "clear", "service", self._service, "account", account],
            capture_output=True,
            text=True,
        )
        return res.returncode == 0

    def list_accounts(self) -> List[str]:
        res = subprocess.run(
            ["secret-tool", "search", "--all", "service", self._service],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            return []
        accounts: List[str] = []
        for line in res.stdout.splitlines():
            s = line.strip()
            if s.startswith("attribute.account = "):
                accounts.append(s.split("=", 1)[1].strip())
        return sorted(set(accounts))


def get_secret_backend() -> BaseSecretBackend:
    """Resolve the active secret storage backend for the current OS / environment."""
    override = (os.environ.get("MCPX_KEYCHAIN_BACKEND") or "").strip().lower()
    if override == "file" or os.environ.get("MCPX_SECRETS_FILE"):
        return FileSecretBackend()
    if override == "memory":
        return MemorySecretBackend()

    if sys.platform == "win32":
        return WindowsCredentialBackend()
    if sys.platform == "darwin":
        if shutil.which("security"):
            return MacOSKeychainBackend()
        return FileSecretBackend()
    if sys.platform.startswith("linux"):
        if LinuxSecretServiceBackend.is_available():
            return LinuxSecretServiceBackend()
        return FileSecretBackend()
    return FileSecretBackend()


class SecretStore:
    """High-level keychain secret manager and runtime resolver."""

    def __init__(self, backend: Optional[BaseSecretBackend] = None):
        self.backend = backend or get_secret_backend()

    @staticmethod
    def account_id(slug: str, key: str) -> str:
        return f"{slug.strip().lower()}/{key.strip()}"

    def set(self, slug: str, key: str, value: str) -> str:
        """Store secret in OS keychain and return its keychain:// reference URI."""
        if not slug or not slug.strip():
            raise McpxError("Server slug cannot be empty.", title="Invalid Argument")
        if not key or not key.strip():
            raise McpxError("Secret key cannot be empty.", title="Invalid Argument")
        acct = self.account_id(slug, key)
        self.backend.set_secret(acct, value)
        return make_secret_ref(slug, key)

    def get(self, slug: str, key: str) -> Optional[str]:
        """Retrieve raw secret value for (slug, key) from OS keychain."""
        acct = self.account_id(slug, key)
        return self.backend.get_secret(acct)

    def delete(self, slug: str, key: str) -> bool:
        """Delete secret for (slug, key) from OS keychain."""
        acct = self.account_id(slug, key)
        return self.backend.delete_secret(acct)

    def list_keys(self, slug: Optional[str] = None) -> List[Tuple[str, str]]:
        """List stored (slug, key) tuples, optionally filtered by slug."""
        slug_filter = slug.strip().lower() if slug else None
        results: List[Tuple[str, str]] = []
        for acct in self.backend.list_accounts():
            if "/" not in acct:
                continue
            s, k = acct.split("/", 1)
            if slug_filter and s != slug_filter:
                continue
            results.append((s, k))
        return results

    def resolve_value(self, value: str) -> str:
        """Resolve a value if it is a keychain:// URI, otherwise return as-is."""
        parsed = parse_secret_ref(value)
        if not parsed:
            return value
        slug, key = parsed
        secret = self.get(slug, key)
        if secret is None:
            raise McpxError(
                f"Secret '{value}' was not found in {self.backend.backend_name}.",
                suggestion=f"Set it with: mcpx auth set {slug} {key}",
                title="Missing Keychain Secret",
            )
        return secret

    def resolve_mapping(self, mapping: Optional[Dict[str, str]]) -> Dict[str, str]:
        """Resolve all keychain:// references inside an env or headers dict."""
        if not mapping:
            return {}
        resolved: Dict[str, str] = {}
        for k, v in mapping.items():
            resolved[k] = self.resolve_value(v) if is_secret_ref(v) else v
        return resolved


def resolve_server_secrets(
    env: Optional[Dict[str, str]] = None,
    headers: Optional[Dict[str, str]] = None,
    store: Optional[SecretStore] = None,
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Resolve keychain:// references in both env and headers dicts."""
    st = store or SecretStore()
    return st.resolve_mapping(env), st.resolve_mapping(headers)
