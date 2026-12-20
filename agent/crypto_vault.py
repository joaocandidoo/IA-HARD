"""
Camada Criptográfica Profissional (Enterprise-Grade) para o Banco de Dados Seguro.

Recursos implementados:
- KDF memória-dura: Scrypt (N=32768, r=8, p=1, chave de 256 bits) com salt de 32 bytes.
- Envelope Encryption: Master Key (KEK derivada de usuário/senha) embrulha a Data Encryption Key (DEK)
  aleatória de 256 bits via AES-256-GCM.
- Criptografia Autenticada de Registros (AEAD): AES-256-GCM com nonce aleatório de 96 bits por registro
  e AAD (Additional Authenticated Data) vinculando tabela, timestamp e versão da chave.
- Cadeia de Integridade HMAC-SHA256 (Tamper-Evident Audit Chain) com chave dedicada derivada via HKDF.
- Proteção local de segredo via Windows DPAPI (CryptProtectData — vinculado ao usuário Windows atual).
- Restrição de permissões NTFS (icacls) nos arquivos do cofre.
- Geração de certificado TLS/X.509 local (2048-bit RSA / SHA-256) para modo HTTPS opcional.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import subprocess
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

SCRYPT_N = 2**15  # 32768 (forte e rápido o suficiente para 8 GB RAM)
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32  # 256 bits
NONCE_LEN = 12  # 96 bits (padrão NIST SP 800-38D para AES-GCM)


# === Windows DPAPI (CryptProtectData / CryptUnprotectData) ===
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_protect(plaintext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Protege bytes usando Windows DPAPI (somente o usuário Windows atual pode descriptografar)."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    buf_in = ctypes.create_string_buffer(plaintext, len(plaintext))
    blob_in = _DATA_BLOB(len(plaintext), buf_in)

    buf_ent = ctypes.create_string_buffer(entropy, len(entropy))
    blob_ent = _DATA_BLOB(len(entropy), buf_ent)

    blob_out = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "ThermalAI Secure Vault",
        ctypes.byref(blob_ent),
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    ):
        raise OSError(f"CryptProtectData falhou (erro Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def dpapi_unprotect(ciphertext: bytes, entropy: bytes = b"ThermalAI-Vault-v1") -> bytes:
    """Descriptografa bytes protegidos pelo Windows DPAPI do usuário atual."""
    if os.name != "nt":
        raise RuntimeError("DPAPI disponível apenas no Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    buf_in = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    blob_in = _DATA_BLOB(len(ciphertext), buf_in)

    buf_ent = ctypes.create_string_buffer(entropy, len(entropy))
    blob_ent = _DATA_BLOB(len(entropy), buf_ent)

    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        ctypes.byref(blob_ent),
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    ):
        raise OSError(f"CryptUnprotectData falhou (erro Win32 {kernel32.GetLastError()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def harden_file_acl(path: Path) -> bool:
    """Restringe ACL NTFS do arquivo apenas para o usuário atual e SYSTEM."""
    if os.name != "nt" or not path.exists():
        return False
    user = os.environ.get("USERNAME")
    if not user:
        return False
    try:
        proc = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)", "SYSTEM:(F)"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def derive_kek(username: str, password: str, salt: bytes) -> bytes:
    """Deriva chave mestra (KEK 256 bits) usando Scrypt memória-duro."""
    material = f"{username.strip()}:{password}".encode("utf-8")
    kdf = Scrypt(salt=salt, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return kdf.derive(material)


def derive_subkey(master_dek: bytes, info: bytes) -> bytes:
    """Deriva subchaves isoladas (ex.: dados vs. auditoria HMAC) via HKDF-SHA256."""
    hkdf = HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None, info=info)
    return hkdf.derive(master_dek)


def hash_password_scrypt(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt_b = salt if salt is not None else os.urandom(32)
    kdf = Scrypt(salt=salt_b, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return salt_b, kdf.derive(password.encode("utf-8"))


def verify_password_scrypt(password: str, salt: bytes, expected_hash: bytes) -> bool:
    _, computed = hash_password_scrypt(password, salt)
    return hmac.compare_digest(computed, expected_hash)


def hash_session_token(token: str) -> str:
    """Nunca armazena o token de sessão em claro no banco — apenas seu SHA-256."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class VaultCipher:
    """Motor AEAD AES-256-GCM + Cadeia HMAC-SHA256 para criptografia de ponta a ponta."""

    def __init__(self, deks_by_version: dict[int, bytes], active_version: int) -> None:
        if active_version not in deks_by_version:
            raise ValueError(f"Versão ativa {active_version} ausente no keyring.")
        self._deks = dict(deks_by_version)
        self.active_version = active_version
        self._data_aes: dict[int, AESGCM] = {
            ver: AESGCM(derive_subkey(dek, b"thermal-ai:data-aes256gcm:v1"))
            for ver, dek in self._deks.items()
        }
        self._audit_keys: dict[int, bytes] = {
            ver: derive_subkey(dek, b"thermal-ai:audit-hmac-sha256:v1")
            for ver, dek in self._deks.items()
        }

    def encrypt_json(self, obj: Any, aad_context: str) -> tuple[bytes, bytes, int]:
        """Criptografa objeto JSON com AES-256-GCM + AAD. Retorna (nonce, ciphertext, key_version)."""
        plaintext = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        nonce = os.urandom(NONCE_LEN)
        ver = self.active_version
        aad = f"{aad_context}|kv:{ver}".encode("utf-8")
        ciphertext = self._data_aes[ver].encrypt(nonce, plaintext, aad)
        return nonce, ciphertext, ver

    def decrypt_json(self, nonce: bytes, ciphertext: bytes, key_version: int, aad_context: str) -> Any:
        """Descriptografa e autentica objeto JSON (falha com InvalidTag se houver qualquer adulteração)."""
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
        """Calcula HMAC-SHA256 encadeado (tamper-evident log)."""
        ver = self.active_version if key_version is None else key_version
        key = self._audit_keys[ver]
        mac = hmac.new(key, digestmod=hashlib.sha256)
        mac.update(prev_hash.encode("utf-8"))
        mac.update(b"|")
        mac.update(ts.encode("utf-8"))
        mac.update(b"|")
        mac.update(actor.encode("utf-8"))
        mac.update(b"|")
        mac.update(event_type.encode("utf-8"))
        mac.update(b"|")
        mac.update(ciphertext)
        return mac.hexdigest()

    @staticmethod
    def wrap_dek(dek: bytes, kek: bytes, username: str, key_version: int) -> tuple[bytes, bytes]:
        nonce = os.urandom(NONCE_LEN)
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        wrapped = AESGCM(kek).encrypt(nonce, dek, aad)
        return nonce, wrapped

    @staticmethod
    def unwrap_dek(nonce: bytes, wrapped_dek: bytes, kek: bytes, username: str, key_version: int) -> bytes:
        aad = f"thermal-ai:wrap-dek:v1:{username.strip()}:kv:{key_version}".encode("utf-8")
        return AESGCM(kek).decrypt(nonce, wrapped_dek, aad)


def ensure_local_tls_certificate(tls_dir: Path) -> tuple[Path, Path]:
    """Gera certificado TLS X.509 local para 127.0.0.1/localhost (modo HTTPS ponta a ponta)."""
    tls_dir.mkdir(parents=True, exist_ok=True)
    cert_path = tls_dir / "localhost_cert.pem"
    key_path = tls_dir / "localhost_key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Thermal AI Local Vault"),
            x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1"),
        ]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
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
