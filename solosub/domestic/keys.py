"""Read only explicitly configured user keys. Never serialize the credentials."""

import ctypes as c
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..distribution import IS_MAC, USER

STORE = (
    Path(os.environ.get("LOCALAPPDATA", ".")) / "Codex-SubtitleLab"
    if os.name == "nt"
    else USER / "settings"
)
SOURCES = {
    "Doubao": ("DOUBAO_API_KEY", "ARK_API_KEY"),
    "Qwen": ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
    "DeepSeek": ("DEEPSEEK_API_KEY",),
    "Astra": ("OPENAI_API_KEY",),
    "MiMo": ("MIMO_API_KEY",),
    "OpenRouter": ("OPENROUTER_API_KEY",),
}


def known(provider):
    return provider in SOURCES or bool(re.fullmatch("Custom-[0-9a-f]{20}", provider))


class _Blob(c.Structure):
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


def _windows(value: bytes, protect: bool):
    if os.name != "nt":
        raise ValueError("请使用环境变量配置密钥。")
    buf = c.create_string_buffer(value)
    raw = _Blob(len(value), c.addressof(buf))
    out = _Blob()
    fn = (
        c.windll.crypt32.CryptProtectData
        if protect
        else c.windll.crypt32.CryptUnprotectData
    )
    try:
        if not fn(c.byref(raw), None, None, None, None, 1, c.byref(out)):
            raise ValueError("无法在当前 Windows 用户下打开凭据。")
        return c.string_at(out.data, out.size)
    finally:
        c.memset(c.addressof(buf), 0, len(value))
        if out.data:
            c.memset(out.data, 0, out.size)
            c.windll.kernel32.LocalFree(c.c_void_p(out.data))


def valid(provider, raw):
    key = raw.strip("\x00 \t\r\n")
    if (
        not known(provider)
        or not re.fullmatch(r"[A-Za-z0-9._~+=/-]{6,512}", key)
        or (provider in SOURCES and len(key) < 15)
    ):
        raise ValueError("密钥格式有误，请检查是否带有引号或空格。")
    if provider == "Qwen" and (not key.startswith("sk-") or key.startswith("sk-sp-")):
        raise ValueError("请使用能调用音频模型的千问按量计费密钥。")
    return key


def _vault():
    """The macOS backend is reserved for the explicit old-session import."""
    if IS_MAC:
        from keyring.backends.macOS import Keyring
    else:
        from keyring.backends.SecretService import Keyring
    return Keyring()


def _linux_secret(name, value=None):
    if IS_MAC or os.name == "nt":
        raise RuntimeError("系统凭据服务不适用于此平台。")
    try:
        service = "studio.solosub"
        backend = _vault()
        if value is not None:
            backend.set_password(service, name, value)
        return backend.get_password(service, name) or ""
    except Exception as exc:
        if value is None:
            return ""
        raise ValueError("系统钥匙串不可用，请先解锁钥匙串或使用环境变量。") from exc


def protect(value: bytes, encrypt: bool, *, previous=None):
    """Windows DPAPI or a per-account SecretBox key, without changing the project format."""
    if IS_MAC:
        from . import mac_credentials
        return mac_credentials.protect(value, encrypt, previous=previous)
    if os.name == "nt":
        return _windows(value, encrypt)
    from nacl.secret import SecretBox
    from nacl.exceptions import CryptoError

    key = _linux_secret("project-storage-v1")
    if not key and encrypt:
        key = _linux_secret("project-storage-v1", os.urandom(SecretBox.KEY_SIZE).hex())
    if not key:
        raise ValueError("找不到本机项目密钥。")
    try:
        box = SecretBox(bytes.fromhex(key))
        return bytes(box.encrypt(value)) if encrypt else box.decrypt(value)
    except (CryptoError, ValueError) as exc:
        raise ValueError("无法读取已保存的项目会话。") from exc


def install(provider, value, *, replace=False):
    key = valid(provider, value)
    if IS_MAC:
        from . import mac_credentials
        return mac_credentials.api_key(provider, key, replace=replace)
    if os.name != "nt":
        if not replace and _linux_secret(provider):
            raise FileExistsError("已经配置，未覆盖。")
        if _linux_secret(provider, key) != key:
            raise ValueError("凭据校验失败。")
        return
    STORE.mkdir(parents=True, exist_ok=True)
    path = STORE / (provider + ".dpapi")
    if path.exists() and not replace:
        raise FileExistsError("已经配置，未覆盖。")
    enc = _windows(key.encode("utf-16-le"), True)
    if _windows(enc, False).decode("utf-16-le") != key:
        raise ValueError("凭据校验失败。")
    tmp = path.with_suffix(".dpapi.tmp")
    tmp.write_text(enc.hex(), encoding="ascii")
    tmp.replace(path)


def get(provider):
    if not known(provider):
        raise ValueError("未知密钥类型。")
    for name in SOURCES.get(provider, ()):
        if os.getenv(name):
            return valid(provider, os.environ[name])
    if IS_MAC:
        from . import mac_credentials
        return mac_credentials.api_key(provider)
    if os.name != "nt":
        saved = _linux_secret(provider)
        return valid(provider, saved) if saved else ""
    path = STORE / (provider + ".dpapi")
    if path.is_file():
        raw = _windows(bytes.fromhex(path.read_text("ascii").strip()), False)
        return valid(provider, raw.decode("utf-16-le" if b"\0" in raw else "utf-8"))
    return ""


@dataclass(frozen=True)
class Credentials:
    seed: str = field(repr=False)
    omni: str = field(repr=False)
    text: str = field(repr=False)
    extra: dict = field(default_factory=dict, repr=False)

    def for_role(self, role):
        if role in self.extra:
            return self.extra[role]
        if role in ("clock", "web"):
            return self.omni
        if role == "analysis":
            return self.text
        return getattr(self, role)

    @classmethod
    def local(cls, routes=None, *, web=True, auto=None):
        from .models import resolve, roles_in_use, agy_path

        selected = roles_in_use(resolve(routes), web, web if auto is None else auto)
        if any(r.vendor == "Neon" for r in selected.values()) and not agy_path():
            raise ValueError("找不到 agy CLI，请先安装并登录。")
        values = {
            key: get(key)
            for key in dict.fromkeys(r.secret for r in selected.values() if r.secret)
        }
        missing = [p for p, v in values.items() if not v]
        if missing:
            raise ValueError(
                "国产联合缺少密钥　" + "、".join(missing) + "。请先配置密钥。"
            )
        extra = {role: values.get(r.secret, "") for role, r in selected.items()}
        return cls(extra["seed"], extra["omni"], extra["text"], extra)
