"""Account-local macOS credentials. Only an explicit import may access the old Keychain."""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
from contextlib import contextmanager

from ..distribution import USER

PROJECT = "project-storage-v1"
SECONDARY = "project-additional-v1"
NOTICE = "密钥保存在本机。同一 Mac 账户下有文件访问权限的程序也能读取。"
_BAD = "本地凭据文件或权限异常，请检查 SoloSub 的 credentials 目录。"
_NO_HISTORY = "无法解开旧会话，原文件已保留。"
_LIMIT = 16_000_000


def _regular(fd, mode):
    data = os.fstat(fd)
    if not stat.S_ISREG(data.st_mode) or data.st_uid != os.geteuid() or data.st_nlink != 1:
        raise ValueError(_BAD)
    if stat.S_IMODE(data.st_mode) != mode:
        os.fchmod(fd, mode)


@contextmanager
def _store(*, write=False):
    """Pin the directory and serialize writers, including independent CEP processes."""
    import fcntl

    folder = USER / "credentials"
    if not write and not folder.exists():
        if folder.is_symlink():
            raise ValueError(_BAD)
        yield None
        return
    if folder.resolve() != folder or folder.is_symlink():
        raise ValueError(_BAD)
    if write:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    root = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root)
        if info.st_uid != os.geteuid():
            raise ValueError(_BAD)
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(root, 0o700)
        if not write:
            yield root
            return
        lock = os.open(
            ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600, dir_fd=root,
        )
        try:
            _regular(lock, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield root
        finally:
            os.close(lock)
    finally:
        os.close(root)


def _read(root, name):
    if root is None:
        return ""
    try:
        fd = os.open(name + ".key", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    except FileNotFoundError:
        return ""
    try:
        _regular(fd, 0o600)
        raw = os.read(fd, 513)
    finally:
        os.close(fd)
    if not raw or len(raw) > 512 or not raw.isascii():
        raise ValueError(_BAD)
    return raw.decode("ascii")


def _write(root, name, value, *, replace=False):
    if _read(root, name) and not replace:
        raise FileExistsError("已经配置，未覆盖。")
    temp = ".new-" + secrets.token_hex(16)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(value.encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name + ".key", src_dir_fd=root, dst_dir_fd=root)
    finally:
        try:
            os.unlink(temp, dir_fd=root)
        except FileNotFoundError:
            pass
    if _read(root, name) != value:
        raise ValueError("本地凭据写入校验失败。")


def api_key(provider, value=None, *, replace=False):
    from .keys import known, valid

    if not known(provider):
        raise ValueError("未知密钥类型。")
    with _store(write=value is not None) as root:
        if value is not None:
            _write(root, provider, valid(provider, value), replace=replace)
            return
        saved = _read(root, provider)
        return valid(provider, saved) if saved else ""


def _box(key):
    from nacl.secret import SecretBox

    if not isinstance(key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", key):
        raise ValueError(_NO_HISTORY)
    return SecretBox(bytes.fromhex(key))


def _local_boxes(root):
    return {name: _box(value) for name in (PROJECT, SECONDARY) if (value := _read(root, name))}


def _open(boxes, encrypted):
    from nacl.exceptions import CryptoError

    for box in boxes:
        try:
            return box, box.decrypt(encrypted)
        except (ValueError, CryptoError):
            continue
    raise ValueError(_NO_HISTORY)


def _histories():
    folder = USER / "projects"
    if folder.resolve() != folder or not folder.is_dir():
        return
    for file in folder.glob("*.bin"):
        if re.fullmatch(r"[0-9a-f]{32}\.bin", file.name) and not file.is_symlink() and file.is_file():
            yield file


def protect(value, encrypt, *, previous=None):
    """Preserve the SecretBox format, including the original key when modifying an old file."""
    with _store(write=encrypt) as root:
        boxes = _local_boxes(root)
        if not encrypt:
            return _open(boxes.values(), value)[1]
        if previous is not None:
            # A missing key must never turn an existing history into a brand new one.
            box, _ = _open(boxes.values(), previous)
        elif boxes:
            box = boxes.get(SECONDARY) or boxes[PROJECT]
        else:
            # Leave the original slot available for a later user-initiated import.
            name = SECONDARY if next(_histories(), None) else PROJECT
            key = secrets.token_hex(32)
            _write(root, name, key)
            box = _box(key)
        return bytes(box.encrypt(value))


def _matches(file, boxes):
    try:
        if file.stat().st_size > _LIMIT:
            return False
        _, plain = _open(boxes, file.read_bytes())
        data = json.loads(plain)
        return (
            isinstance(data, dict) and data.get("id") == file.stem
            and isinstance(data.get("threads"), dict) and isinstance(data.get("parents"), dict)
        )
    except (ValueError, OSError, TypeError):
        return False


def migrate_sessions():
    """Only called by the confirmed migration button. Never ask for any provider credential."""
    from .keys import IS_MAC, _vault

    if not IS_MAC:
        raise ValueError("此操作仅供 macOS 旧项目使用。")

    files = list(_histories())
    if not files:
        return "没有需要迁移的旧会话。"
    with _store() as root:
        boxes = _local_boxes(root)
    pending = [file for file in files if not _matches(file, boxes.values())]
    if not pending:
        return "已有会话均可读取，无需迁移。"
    if len(boxes) == 2:
        raise ValueError(_NO_HISTORY)
    # The system dialog can be left open. Never hold a writer lock while waiting for it.
    try:
        key = _vault().get_password("studio.solosub", PROJECT)
    except Exception:
        raise ValueError("未取得旧项目密钥，原会话已保留。") from None
    if not key:
        raise ValueError("钥匙串中没有找到旧项目密钥，原会话已保留。")
    candidate = _box(key)
    verified = [file for file in pending if _matches(file, [candidate])]
    if not verified:
        raise ValueError(_NO_HISTORY)
    with _store(write=True) as root:
        boxes = _local_boxes(root)
        if not all(_matches(file, boxes.values()) for file in verified):
            if len(boxes) == 2:
                raise ValueError(_NO_HISTORY)
            name = PROJECT if PROJECT not in boxes else SECONDARY
            _write(root, name, key)
            if not all(_matches(file, _local_boxes(root).values()) for file in verified):
                raise ValueError(_NO_HISTORY)
    remaining = len(pending) - len(verified)
    suffix = f"另有 {remaining} 个会话未解开，原文件已保留。" if remaining else ""
    return f"已恢复 {len(verified)} 个项目的旧会话。" + suffix
