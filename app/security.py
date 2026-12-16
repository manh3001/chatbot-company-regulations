"""
Logic bảo mật thuần cho chatbot nội bộ: ký session HMAC, rate-limit in-memory,
kiểm tra API key. Chỉ dùng chuẩn thư viện. Có thể test không cần dựng server.
"""
import os
import hmac
import time
import uuid
import hashlib
import logging
import threading

logger = logging.getLogger(__name__)

# --- Session signing ---------------------------------------------------------

_env_secret = os.getenv("SESSION_SECRET")
if _env_secret:
    _SECRET = _env_secret.encode("utf-8")
else:
    _SECRET = os.urandom(32)
    logger.warning(
        "⚠️ SESSION_SECRET chưa đặt — dùng secret tạm theo tiến trình; "
        "session cũ sẽ mất khi restart. Hãy đặt SESSION_SECRET trong .env."
    )


def _sign(raw: str) -> str:
    return hmac.new(_SECRET, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def issue_session() -> str:
    """Cấp một session token mới đã ký: '<uuid_hex>.<sig>'."""
    raw = uuid.uuid4().hex
    return f"{raw}.{_sign(raw)}"


def verify_session(token) -> bool:
    """True nếu token do server này ký (chữ ký khớp bí mật hiện tại)."""
    if not token or not isinstance(token, str) or "." not in token:
        return False
    raw, sig = token.rsplit(".", 1)
    return hmac.compare_digest(sig, _sign(raw))
