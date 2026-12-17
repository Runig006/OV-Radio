import base64
import hashlib
import hmac
import os
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ov_radio.config import get_settings

# What starts a text this cipher encrypted, with the version of its format
ENCRYPTED_PREFIX = "enc:v1:"
NONCE_BYTES = 12
KEY_BYTES = 32

# The labels of the keys derived from OV_RADIO_SECRET_KEY: each use has its own, and none is the key that signs the
# session cookie
ENCRYPT_INFO = b"ov-radio secret-encrypt"
LOOKUP_INFO = b"ov-radio api-key-lookup"


class SecretCipher:
    # Encrypts the secrets kept in the database (API keys, secret settings) with AES-GCM, a random nonce each time, and
    # makes the lookup hash of an API key with HMAC-SHA256: the database alone neither opens nor checks them

    def __init__(self, secret_key: str) -> None:
        self.aesgcm = AESGCM(self.derive_key(secret_key, ENCRYPT_INFO))
        self.lookup_key = self.derive_key(secret_key, LOOKUP_INFO)

    def derive_key(self, secret_key: str, info: bytes) -> bytes:
        hkdf = HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=info)
        return hkdf.derive(secret_key.encode())

    def encrypt(self, text: str) -> str:
        nonce = os.urandom(NONCE_BYTES)
        sealed = self.aesgcm.encrypt(nonce, text.encode(), None)
        return ENCRYPTED_PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")

    def decrypt(self, token: str) -> str:
        # A changed text, or one encrypted with another OV_RADIO_SECRET_KEY, raises ValueError
        raw = base64.urlsafe_b64decode(token.removeprefix(ENCRYPTED_PREFIX))
        try:
            opened = self.aesgcm.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], None)
        except InvalidTag as error:
            raise ValueError("The secret cannot be decrypted: OV_RADIO_SECRET_KEY is not the one it was saved with") from error
        return opened.decode()

    def is_encrypted(self, value: object) -> bool:
        return isinstance(value, str) and value.startswith(ENCRYPTED_PREFIX)

    def make_lookup_hash(self, text: str) -> str:
        return hmac.new(self.lookup_key, text.encode(), hashlib.sha256).hexdigest()


@lru_cache
def get_secret_cipher() -> SecretCipher:
    return SecretCipher(get_settings().secret_key)
