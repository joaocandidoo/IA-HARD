"""Criptografia do banco local: Scrypt, AES-256-GCM (envelope), HMAC, DPAPI e TLS local."""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.x509.oid import NameOID

from .win32_native import run_command

# N=32768 equilibra custo contra força bruta com uso seguro de memória em máquinas de 8 GB
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32
NONCE_LEN = 12


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(raw: bytes) -> tuple[_DATA_BLOB, ctypes.Array[ctypes.c_char]]:
    buf = ctypes.create_string_buffer(raw, len(raw))
    return _DATA_BLOB(len(raw), buf), buf


def dpapi_protect(plaintext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Cifra bytes vinculados à conta Windows atual via CryptProtectData."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    blob_in, _b1 = _make_blob(plaintext)
    blob_ent, _b2 = _make_blob(entropy)
    blob_out = _DATA_BLOB()

    # Flag 0x1 = CRYPTPROTECT_UI_FORBIDDEN
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in), "ThermalAI Secure Vault", ctypes.byref(blob_ent),
        None, None, 0x1, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptProtectData falhou (Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def dpapi_unprotect(ciphertext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Decifra bytes previamente protegidos pelo DPAPI do usuário atual."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    blob_in, _b1 = _make_blob(ciphertext)
    blob_ent, _b2 = _make_blob(entropy)
    blob_out = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, ctypes.byref(blob_ent),
        None, None, 0x1, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData falhou (Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def harden_file_acl(path: Path) -> bool:
    """Limita acesso NTFS do arquivo ao usuário logado e ao SYSTEM."""
    user = os.environ.get("USERNAME")
    if os.name != "nt" or not user or not path.exists():
        return False
    ok, _, _ = run_command(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)", "SYSTEM:(F)"],
        timeout=10,
    )
    return ok


def derive_kek(username: str, password: str, salt: bytes) -> bytes:
    material = f"{username.strip()}:{password}".encode("utf-8")
    return Scrypt(salt=salt, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(material)


def derive_subkey(master_dek: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=info).derive(master_dek)


def hash_password_scrypt(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt_b = salt if salt is not None else os.urandom(32)
    digest = Scrypt(salt=salt_b, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password.encode("utf-8"))
    return salt_b, digest


def verify_password_scrypt(password: str, salt: bytes, expected_hash: bytes) -> bool:
    _, computed = hash_password_scrypt(password, salt)
    return hmac.compare_digest(computed, expected_hash)


def hash_session_token(token: str) -> str:
    """Gera SHA-256 para guardar no banco em vez do cookie em texto puro."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class VaultCipher:
    """Cifra registros JSON com AES-256-GCM e assina a trilha de auditoria com HMAC-SHA256."""

    def __init__(self, deks_by_version: dict[int, bytes], active_version: int) -> None:
        if active_version not in deks_by_version:
            raise ValueError(f"Versão ativa {active_version} ausente no keyring.")
        self._deks = dict(deks_by_version)
        self.active_version = active_version
        self._data_aes = {
            ver: AESGCM(derive_subkey(dek, b"thermal-ai:data-aes256gcm:v1"))
            for ver, dek in self._deks.items()
        }
        self._audit_keys = {
            ver: derive_subkey(dek, b"thermal-ai:audit-hmac-sha256:v1")
            for ver, dek in self._deks.items()
        }

    def iter_deks(self) -> list[tuple[int, bytes]]:
        return list(self._deks.items())

    def next_key_version(self) -> int:
        return max(self._deks) + 1

    def with_new_dek(self, version: int, dek: bytes) -> VaultCipher:
        return VaultCipher({**self._deks, version: dek}, active_version=version)

    def encrypt_json(self, obj: Any, aad_context: str) -> tuple[bytes, bytes, int]:
        plaintext = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        nonce = os.urandom(NONCE_LEN)
        ver = self.active_version
        aad = f"{aad_context}|kv:{ver}".encode("utf-8")
        return nonce, self._data_aes[ver].encrypt(nonce, plaintext, aad), ver

    def decrypt_json(self, nonce: bytes, ciphertext: bytes, key_version: int, aad_context: str) -> Any:
        aes = self._data_aes.get(key_version)
        if aes is None:
            raise KeyError(f"Chave DEK versão {key_version} não disponível.")
        aad = f"{aad_context}|kv:{key_version}".encode("utf-8")
        plaintext = aes.decrypt(nonce, ciphertext, aad)
        return json.loads(plaintext.decode("utf-8"))

    def compute_audit_mac(
        self,
        prev_hash: str,
        ts: str,
        actor: str,
        event_type: str,
        ciphertext: bytes,
        key_version: int | None = None,
    ) -> str:
        ver = self.active_version if key_version is None else key_version
        mac = hmac.new(self._audit_keys[ver], digestmod=hashlib.sha256)
        for part in (prev_hash, "|", ts, "|", actor, "|", event_type, "|"):
            mac.update(part.encode("utf-8"))
        mac.update(ciphertext)
        return mac.hexdigest()

    @staticmethod
    def wrap_dek(dek: bytes, kek: bytes, username: str, key_version: int) -> tuple[bytes, bytes]:
        nonce = os.urandom(NONCE_LEN)
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        return nonce, AESGCM(kek).encrypt(nonce, dek, aad)

    @staticmethod
    def unwrap_dek(nonce: bytes, wrapped_dek: bytes, kek: bytes, username: str, key_version: int) -> bytes:
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        return AESGCM(kek).decrypt(nonce, wrapped_dek, aad)


def ensure_local_tls_certificate(tls_dir: Path) -> tuple[Path, Path]:
    """Cria (uma única vez) certificado X.509 local para 127.0.0.1/localhost."""
    tls_dir.mkdir(parents=True, exist_ok=True)
    cert_path = tls_dir / "localhost_cert.pem"
    key_path = tls_dir / "localhost_key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Thermal AI Local Vault"),
            x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    key_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    harden_file_acl(key_path)
    return cert_path, key_path
