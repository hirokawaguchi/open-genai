"""連携 URL とフィードトークンの暗号化。

CALENDAR_SECRET、無ければ INTERNAL_SIGNING_SECRET から鍵を作る。
どちらも無いときだけ、データ用ボリュームの鍵ファイルを使う。
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


class CryptoError(Exception):
    pass


def _fernet(material: str) -> Fernet:
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def load_fernet(key_path: str) -> Fernet:
    secret = (
        os.environ.get("CALENDAR_SECRET") or os.environ.get("INTERNAL_SIGNING_SECRET") or ""
    ).strip()
    if secret:
        return _fernet(secret)
    if os.path.exists(key_path):
        material = open(key_path, encoding="utf-8").read().strip()
        if not material:
            raise CryptoError("暗号鍵が空です")
        return _fernet(material)
    parent = os.path.dirname(key_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    material = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    with open(key_path, "w", encoding="utf-8") as handle:
        handle.write(material)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return _fernet(material)


def encrypt(fernet: Fernet, value: str) -> str:
    return fernet.encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(fernet: Fernet, token: str) -> str:
    try:
        return fernet.decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise CryptoError("保存した連携情報を復号できません。登録し直してください。") from exc
