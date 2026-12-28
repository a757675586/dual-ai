"""Pure-Python 3.10+ stdlib RFC 8032 Ed25519 & Minisign signature verifier.

Zero third-party dependencies: uses Python native bigints, `hashlib.sha512`, and
`hashlib.blake2b` to cryptographically verify `SHA256SUMS.txt.minisig` release manifests
against a pinned public key without requiring commercial code-signing certificates.
"""
from __future__ import annotations

import base64
import hashlib
import os


class MinisignError(ValueError):
    """Raised when a Minisign public key, signature file, or cryptographic verification fails."""


# ---- Pure-Python RFC 8032 Ed25519 Verification ----

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _ed_xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _ed_xrecover(_BY)
_B = (_BX % _P, _BY % _P, 1, (_BX * _BY) % _P)
_ID = (0, 1, 1, 0)


def _ed_add(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (t1 * 2 * _D * t2) % _P
    d = (z1 * 2 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _ed_scalarmult(pt: tuple[int, int, int, int], scalar: int) -> tuple[int, int, int, int]:
    res = _ID
    addend = pt
    k = scalar
    while k > 0:
        if k & 1:
            res = _ed_add(res, addend)
        addend = _ed_add(addend, addend)
        k >>= 1
    return res


def _ed_encode_point(pt: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = pt
    zi = pow(z, _P - 2, _P)
    x = (x * zi) % _P
    y = (y * zi) % _P
    bits = y | ((x & 1) << 255)
    return bits.to_bytes(32, "little")


def _ed_decode_point(raw: bytes) -> tuple[int, int, int, int] | None:
    if len(raw) != 32:
        return None
    val = int.from_bytes(raw, "little")
    y = val & ((1 << 255) - 1)
    sign = (val >> 255) & 1
    if y >= _P:
        return None
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if xx == 0:
        if sign == 1:
            return None
        return (0, y, 1, 0)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if (x * x - xx) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def verify_ed25519(pubkey: bytes, message: bytes, signature: bytes) -> bool:
    """Verify an RFC 8032 Ed25519 signature over `message` (rejecting S >= L and low-order pubkeys)."""
    if len(pubkey) != 32 or len(signature) != 64:
        return False
    a_pt = _ed_decode_point(pubkey)
    r_pt = _ed_decode_point(signature[:32])
    if a_pt is None or r_pt is None:
        return False
    # Reject small-order / torsion public keys (cofactor 8 check: 8*A == identity)
    if _ed_encode_point(_ed_scalarmult(a_pt, 8)) == _ed_encode_point(_ID):
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + pubkey + message).digest(), "little") % _L
    lhs = _ed_scalarmult(_B, s)
    rhs = _ed_add(r_pt, _ed_scalarmult(a_pt, h))
    return _ed_encode_point(lhs) == _ed_encode_point(rhs)


def _ed25519_sign_for_tests(seed_32: bytes, message: bytes) -> tuple[bytes, bytes]:
    """Deterministic RFC 8032 Ed25519 signer (used for self-tests & key generation verification)."""
    if len(seed_32) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = hashlib.sha512(seed_32).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    prefix = h[32:]
    pub = _ed_encode_point(_ed_scalarmult(_B, a))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % _L
    r_bytes = _ed_encode_point(_ed_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(r_bytes + pub + message).digest(), "little") % _L
    s = (r + k * a) % _L
    return pub, r_bytes + s.to_bytes(32, "little")


# ---- Minisign Format Parser & Verifier ----


def parse_minisign_pubkey(pubkey_text: str) -> tuple[bytes, bytes]:
    """Parse a Minisign public key string/file into `(key_id_8, ed25519_pub_32)`."""
    lines = [ln.strip() for ln in str(pubkey_text or "").splitlines() if ln.strip()]
    b64_line = ""
    for ln in lines:
        if ln.lower().startswith("untrusted comment:"):
            continue
        b64_line = ln
        break
    if not b64_line:
        raise MinisignError("Minisign 公钥为空")
    try:
        raw = base64.b64decode(b64_line, validate=True)
    except Exception as exc:
        raise MinisignError(f"Minisign 公钥 Base64 无效：{exc}") from exc
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise MinisignError("Minisign 公钥格式无效（需要 42 字节 Ed 前缀）")
    return raw[2:10], raw[10:42]


def parse_minisign_signature(sig_text: str) -> tuple[bytes, bytes, bytes, str, bytes]:
    """Parse a 4-line `.minisig` file into `(alg_2, key_id_8, sig_64, trusted_comment, global_sig_64)`."""
    lines = [ln.rstrip("\r") for ln in str(sig_text or "").splitlines() if ln.strip()]
    if len(lines) < 4:
        raise MinisignError("Minisign 签名文件格式不完整（少于 4 行）")
    if not lines[0].lower().startswith("untrusted comment:"):
        raise MinisignError("Minisign 签名缺少 untrusted comment 头")
    if not lines[2].lower().startswith("trusted comment:"):
        raise MinisignError("Minisign 签名缺少 trusted comment 头")
    try:
        sig_blob = base64.b64decode(lines[1].strip(), validate=True)
        global_sig = base64.b64decode(lines[3].strip(), validate=True)
    except Exception as exc:
        raise MinisignError(f"Minisign 签名 Base64 解析失败：{exc}") from exc
    if len(sig_blob) != 74 or len(global_sig) != 64:
        raise MinisignError("Minisign 签名长度无效")
    alg = sig_blob[:2]
    if alg not in (b"Ed", b"ED"):
        raise MinisignError(f"不支持的 Minisign 算法标识：{alg!r}")
    key_id = sig_blob[2:10]
    sig_64 = sig_blob[10:74]
    trusted_comment = lines[2][len("trusted comment:") :].lstrip()
    return alg, key_id, sig_64, trusted_comment, global_sig


def verify_minisign_bytes(data: bytes, sig_text: str, pubkey_text: str) -> tuple[bool, str]:
    """Verify `data` against a `.minisig` signature and Minisign public key.

    Returns `(True, trusted_comment)` on success, or raises `MinisignError` on failure.
    """
    pub_key_id, pub_32 = parse_minisign_pubkey(pubkey_text)
    alg, sig_key_id, sig_64, trusted_comment, global_sig = parse_minisign_signature(sig_text)
    if pub_key_id != sig_key_id:
        raise MinisignError("Minisign 密钥 ID 不匹配，已拒绝未信任签发者")

    payload = hashlib.blake2b(data, digest_size=64).digest() if alg == b"ED" else data
    if not verify_ed25519(pub_32, payload, sig_64):
        raise MinisignError("Minisign 主签名校验失败（清单可能已被篡改）")

    tc_msg = sig_64 + trusted_comment.encode("utf-8")
    if not verify_ed25519(pub_32, tc_msg, global_sig):
        raise MinisignError("Minisign trusted comment 全局签名校验失败")

    return True, trusted_comment


def get_pinned_minisign_pubkey() -> str:
    """Return configured Minisign public key (env override or embedded release key)."""
    env_pk = str(os.environ.get("DUAL_AI_MINISIGN_PUBKEY") or "").strip()
    if env_pk:
        return env_pk
    return ""
