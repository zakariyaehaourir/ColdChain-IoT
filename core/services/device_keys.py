import hashlib
import hmac
import secrets


class ApiKeyService:
    """Issues and verifies high-entropy device API keys.

    Only the SHA-256 hash of a key is stored in the database; the raw key is
    returned once to the caller.
    """

    def generate(self) -> str:
        return secrets.token_urlsafe(32)

    def hash(self, raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def verify(self, raw_key: str | None, key_hash: str | None) -> bool:
        if not raw_key or not key_hash:
            return False
        return hmac.compare_digest(self.hash(raw_key), key_hash)

    def issue(self) -> tuple[str, str]:
        raw_key = self.generate()
        return raw_key, self.hash(raw_key)
