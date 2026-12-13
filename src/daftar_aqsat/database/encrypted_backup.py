"""Password-encrypted backup container (format version 1).

Layout::

    MAGIC (14 bytes) | version (1 byte) | header length (4 bytes, BE)
    | JSON header | chunk records...

The plaintext is a ZIP archive.  It is encrypted in 1 MiB chunks with
AES-256-GCM; the key is derived from the owner's password with scrypt
(N=2**17, r=8, p=1, 32-byte key, random 16-byte salt).  Every chunk is
authenticated with the header, its index and a final-chunk flag as
associated data, so tampering, reordering and truncation are all
detected.  The password itself is never stored anywhere.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"DAFTAR-BACKUP\x00"
FORMAT_VERSION = 1
ENCRYPTED_EXTENSION = ".daftar-backup"
MIN_PASSWORD_LENGTH = 10

_CHUNK_SIZE = 1024 * 1024
_SCRYPT_N = 2 ** 17
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LENGTH = 32
_SALT_LENGTH = 16
_NONCE_LENGTH = 12
_MAX_HEADER_BYTES = 64 * 1024
# Bounds accepted from an untrusted header, so a crafted file cannot make
# restore allocate unbounded memory during key derivation.
_MAX_SCRYPT_N = 2 ** 20
_MAX_SCRYPT_MEMORY = 512 * 1024 * 1024


class BackupFormatError(ValueError):
    """The backup file is not a readable Daftar Al-Aqsat backup."""


class BackupPasswordError(BackupFormatError):
    """Missing/weak password, or decryption failed (wrong password/tamper)."""


@dataclass(frozen=True)
class BackupInfo:
    encrypted: bool
    format_version: int | None = None
    schema_version: int | None = None
    created_at: str | None = None


def _password_bytes(password: str | bytes | None, *, creating: bool) -> bytes:
    if password is None or password == "" or password == b"":
        raise BackupPasswordError(
            "يلزم كلمة مرور للنسخة الاحتياطية المشفرة؛ "
            "فقدان كلمة المرور يعني فقدان النسخة نهائيًا.")
    raw = password.encode("utf-8") if isinstance(password, str) else bytes(password)
    if creating and len(password if isinstance(password, str) else raw) < MIN_PASSWORD_LENGTH:
        raise BackupPasswordError(
            f"كلمة مرور النسخة الاحتياطية يجب أن تكون "
            f"{MIN_PASSWORD_LENGTH} أحرف على الأقل.")
    return raw


def _derive_key(password: bytes, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password, salt=salt, n=n, r=r, p=p, dklen=_KEY_LENGTH,
        maxmem=_MAX_SCRYPT_MEMORY + 64 * 1024 * 1024,
    )


def _chunk_nonce(base_nonce: bytes, index: int) -> bytes:
    counter = int.from_bytes(base_nonce, "big") ^ index
    return counter.to_bytes(_NONCE_LENGTH, "big")


def encrypt_stream(source: BinaryIO, target: BinaryIO,
                   password: str | bytes, *, schema_version: int,
                   created_at: str) -> None:
    raw_password = _password_bytes(password, creating=True)
    salt = secrets.token_bytes(_SALT_LENGTH)
    base_nonce = secrets.token_bytes(_NONCE_LENGTH)
    header = {
        "format": "daftar-al-aqsat-backup",
        "version": FORMAT_VERSION,
        "created_at": created_at,
        "schema_version": schema_version,
        "plaintext": "zip",
        "chunk_size": _CHUNK_SIZE,
        "kdf": {
            "name": "scrypt",
            "salt": base64.b64encode(salt).decode("ascii"),
            "n": _SCRYPT_N, "r": _SCRYPT_R, "p": _SCRYPT_P,
            "dklen": _KEY_LENGTH,
        },
        "cipher": {
            "name": "AES-256-GCM",
            "nonce": base64.b64encode(base_nonce).decode("ascii"),
        },
    }
    header_bytes = json.dumps(
        header, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")
    prefix = MAGIC + bytes([FORMAT_VERSION]) + struct.pack(">I", len(header_bytes))
    target.write(prefix)
    target.write(header_bytes)
    key = _derive_key(raw_password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    cipher = AESGCM(key)
    index = 0
    pending = source.read(_CHUNK_SIZE)
    while True:
        following = source.read(_CHUNK_SIZE)
        final = not following
        aad = prefix + header_bytes + struct.pack(">QB", index, int(final))
        ciphertext = cipher.encrypt(_chunk_nonce(base_nonce, index), pending, aad)
        target.write(struct.pack(">I", len(ciphertext)))
        target.write(ciphertext)
        if final:
            break
        pending = following
        index += 1


def _read_header(source: BinaryIO) -> tuple[bytes, dict]:
    prefix = source.read(len(MAGIC) + 1 + 4)
    if len(prefix) < len(MAGIC) + 5 or not prefix.startswith(MAGIC):
        raise BackupFormatError("ملف النسخة الاحتياطية غير معروف الصيغة.")
    version = prefix[len(MAGIC)]
    if version != FORMAT_VERSION:
        raise BackupFormatError(
            f"إصدار صيغة النسخة الاحتياطية ({version}) أحدث مما يدعمه هذا التطبيق.")
    header_length = struct.unpack(">I", prefix[len(MAGIC) + 1:])[0]
    if header_length <= 0 or header_length > _MAX_HEADER_BYTES:
        raise BackupFormatError("ترويسة النسخة الاحتياطية تالفة.")
    header_bytes = source.read(header_length)
    if len(header_bytes) != header_length:
        raise BackupFormatError("ملف النسخة الاحتياطية مقطوع أو تالف.")
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupFormatError("ترويسة النسخة الاحتياطية تالفة.") from exc
    if not isinstance(header, dict) or header.get("format") != "daftar-al-aqsat-backup":
        raise BackupFormatError("ملف النسخة الاحتياطية ليس من هذا التطبيق.")
    return prefix + header_bytes, header


def inspect_stream(source: BinaryIO) -> BackupInfo:
    _prefix, header = _read_header(source)
    return BackupInfo(
        encrypted=True,
        format_version=header.get("version"),
        schema_version=header.get("schema_version"),
        created_at=header.get("created_at"),
    )


def _validated_kdf(header: dict) -> tuple[bytes, int, int, int, bytes, int]:
    try:
        kdf = header["kdf"]
        cipher = header["cipher"]
        if kdf["name"] != "scrypt" or cipher["name"] != "AES-256-GCM":
            raise ValueError
        salt = base64.b64decode(kdf["salt"], validate=True)
        nonce = base64.b64decode(cipher["nonce"], validate=True)
        n, r, p = int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
        dklen = int(kdf["dklen"])
        chunk_size = int(header["chunk_size"])
    except Exception as exc:
        raise BackupFormatError("معاملات تشفير النسخة الاحتياطية غير صالحة.") from exc
    if (
        len(salt) < 16 or len(salt) > 64
        or len(nonce) != _NONCE_LENGTH
        or n < 2 ** 14 or n > _MAX_SCRYPT_N or (n & (n - 1))
        or r < 1 or r > 32 or p < 1 or p > 16
        or 128 * n * r * p > _MAX_SCRYPT_MEMORY
        or dklen != _KEY_LENGTH
        or chunk_size < 4096 or chunk_size > 16 * 1024 * 1024
        or header.get("plaintext") != "zip"
    ):
        raise BackupFormatError("معاملات تشفير النسخة الاحتياطية غير صالحة.")
    return salt, n, r, p, nonce, chunk_size


def decrypt_stream(source: BinaryIO, target: BinaryIO,
                   password: str | bytes | None) -> BackupInfo:
    raw_password = _password_bytes(password, creating=False)
    prefix, header = _read_header(source)
    salt, n, r, p, base_nonce, chunk_size = _validated_kdf(header)
    key = _derive_key(raw_password, salt, n, r, p)
    cipher = AESGCM(key)
    index = 0
    while True:
        length_bytes = source.read(4)
        if len(length_bytes) != 4:
            raise BackupFormatError(
                "ملف النسخة الاحتياطية مقطوع أو تالف؛ لم يتغير أي شيء.")
        length = struct.unpack(">I", length_bytes)[0]
        if length < 16 or length > chunk_size + 16:
            raise BackupFormatError("ملف النسخة الاحتياطية تالف؛ لم يتغير أي شيء.")
        ciphertext = source.read(length)
        if len(ciphertext) != length:
            raise BackupFormatError(
                "ملف النسخة الاحتياطية مقطوع أو تالف؛ لم يتغير أي شيء.")
        # The final flag is authenticated; try final first only when the
        # stream ends right after this chunk, otherwise non-final.
        position = source.tell()
        trailing = source.read(1)
        final = not trailing
        if trailing:
            source.seek(position)
        aad = prefix + struct.pack(">QB", index, int(final))
        try:
            plaintext = cipher.decrypt(
                _chunk_nonce(base_nonce, index), ciphertext, aad)
        except InvalidTag as exc:
            raise BackupPasswordError(
                "تعذر فك تشفير النسخة الاحتياطية: كلمة المرور غير صحيحة "
                "أو الملف تعرض للعبث. لم يتغير أي شيء.") from exc
        target.write(plaintext)
        if final:
            break
        index += 1
        if index > 10_000_000:
            raise BackupFormatError("ملف النسخة الاحتياطية كبير بصورة غير معقولة.")
    return BackupInfo(
        encrypted=True,
        format_version=header.get("version"),
        schema_version=header.get("schema_version"),
        created_at=header.get("created_at"),
    )


def atomic_replace(temp_path: Path, target_path: Path) -> None:
    """fsync the finished temp file, rename over the target, fsync the dir."""
    with temp_path.open("r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp_path, target_path)
    try:
        dir_fd = os.open(target_path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)
