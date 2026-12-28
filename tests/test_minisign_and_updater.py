"""RFC 8032 Ed25519 vectors, Minisign verification, and updater manifest tamper tests."""
from __future__ import annotations

import base64
import hashlib
import pytest

from dual_ai.minisign import (
    MinisignError,
    _ed25519_sign_for_tests,
    verify_ed25519,
    verify_minisign_bytes,
)
from dual_ai.security import SecurityError
from dual_ai import updater


def test_rfc8032_ed25519_official_test_vectors():
    """Verify pure-Python Ed25519 against RFC 8032 Section 7.1 TEST 1, TEST 2, and TEST 3."""
    vectors = [
        # TEST 1 (empty message)
        (
            "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
            b"",
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
        ),
        # TEST 2 (1-byte message 0x72)
        (
            "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
            b"\x72",
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
            "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
        ),
        # TEST 3 (2-byte message 0xaf82)
        (
            "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
            b"\xaf\x82",
            "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
            "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
        ),
    ]
    for pub_hex, msg, sig_hex in vectors:
        pub = bytes.fromhex(pub_hex)
        sig = bytes.fromhex(sig_hex)
        assert verify_ed25519(pub, msg, sig) is True
        # Flipping 1 bit in message or signature MUST fail
        assert verify_ed25519(pub, msg + b"\x00", sig) is False
        bad_sig = bytearray(sig)
        bad_sig[0] ^= 0x01
        assert verify_ed25519(pub, msg, bytes(bad_sig)) is False

    # Wycheproof-style edge vectors: S >= L malleability & small-order/identity public key MUST fail
    from dual_ai.minisign import _L

    pub0 = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig0 = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    s_plus_l = (int.from_bytes(sig0[32:], "little") + _L).to_bytes(32, "little")
    assert verify_ed25519(pub0, b"", sig0[:32] + s_plus_l) is False
    # Identity point (0x01 || 31 zero bytes) is a low-order torsion point -> MUST be rejected
    id_pub = b"\x01" + b"\x00" * 31
    assert verify_ed25519(id_pub, b"", id_pub + (0).to_bytes(32, "little")) is False


def _make_minisign_pair(seed: bytes, data: bytes, *, prehashed: bool = True, trusted_comment: str = "timestamp:1798444800\tfile:SHA256SUMS.txt") -> tuple[str, str]:
    key_id = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    payload = hashlib.blake2b(data, digest_size=64).digest() if prehashed else data
    pub_32, sig_64 = _ed25519_sign_for_tests(seed, payload)
    _, global_sig = _ed25519_sign_for_tests(seed, sig_64 + trusted_comment.encode("utf-8"))
    pub_b64 = base64.b64encode(b"Ed" + key_id + pub_32).decode("ascii")
    alg = b"ED" if prehashed else b"Ed"
    sig_b64 = base64.b64encode(alg + key_id + sig_64).decode("ascii")
    gsig_b64 = base64.b64encode(global_sig).decode("ascii")
    sig_text = (
        "untrusted comment: signature from dual-ai release key\n"
        f"{sig_b64}\n"
        f"trusted comment: {trusted_comment}\n"
        f"{gsig_b64}\n"
    )
    return pub_b64, sig_text


def test_minisign_prehashed_and_pure_verification_and_updater_tamper_blocking(monkeypatch):
    manifest = b"a" * 64 + b"  dual_ai_swarm-1.6.0-py3-none-any.whl\n"
    seed = bytes(range(32))

    # 1. Both standard prehashed (ED) and legacy pure (Ed) Minisign signatures verify cleanly
    for prehashed in (True, False):
        pub_b64, sig_text = _make_minisign_pair(seed, manifest, prehashed=prehashed)
        ok, tc = verify_minisign_bytes(manifest, sig_text, pub_b64)
        assert ok is True and "SHA256SUMS.txt" in tc

        # Tampered manifest MUST fail
        with pytest.raises(MinisignError):
            verify_minisign_bytes(manifest + b" ", sig_text, pub_b64)

        # Tampered trusted comment MUST fail
        bad_tc_sig = sig_text.replace("SHA256SUMS.txt", "EVIL.txt")
        with pytest.raises(MinisignError):
            verify_minisign_bytes(manifest, bad_tc_sig, pub_b64)

    # 2. Updater integration: pinned pubkey + valid signature passes; tampered manifest raises SecurityError!
    pub_b64, sig_text = _make_minisign_pair(seed, manifest, prehashed=True)
    monkeypatch.setenv("DUAL_AI_MINISIGN_PUBKEY", pub_b64)

    def _fake_get_good(url: str, **kwargs) -> bytes:
        return sig_text.encode("utf-8") if url.endswith(".minisig") else manifest

    monkeypatch.setattr(updater, "_https_get_bytes", _fake_get_good)
    sums = updater._fetch_checksums_map(
        {"url": "https://github.com/a757675586/dual-ai/releases/download/v1.6.0/SHA256SUMS.txt"},
        {"url": "https://github.com/a757675586/dual-ai/releases/download/v1.6.0/SHA256SUMS.txt.minisig"},
    )
    assert sums["dual_ai_swarm-1.6.0-py3-none-any.whl"] == "a" * 64

    def _fake_get_tampered(url: str, **kwargs) -> bytes:
        return sig_text.encode("utf-8") if url.endswith(".minisig") else (b"b" * 64 + b"  dual_ai_swarm-1.6.0-py3-none-any.whl\n")

    monkeypatch.setattr(updater, "_https_get_bytes", _fake_get_tampered)
    with pytest.raises(SecurityError, match="Minisign"):
        updater._fetch_checksums_map(
            {"url": "https://github.com/a757675586/dual-ai/releases/download/v1.6.0/SHA256SUMS.txt"},
            {"url": "https://github.com/a757675586/dual-ai/releases/download/v1.6.0/SHA256SUMS.txt.minisig"},
        )
