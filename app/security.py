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

from fastapi import Header, HTTPException, Request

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


def verify_session(token: str | None) -> bool:
    """True nếu token do server này ký (chữ ký khớp bí mật hiện tại)."""
    if not token or not isinstance(token, str) or "." not in token:
        return False
    raw, sig = token.rsplit(".", 1)
    return hmac.compare_digest(sig, _sign(raw))


# --- Rate limiting -----------------------------------------------------------


class RateLimiter:
    """Giới hạn fixed-window theo client, in-memory. per_minute<=0 = tắt."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._lock = threading.Lock()
        self._hits: dict[str, tuple[int, int]] = {}  # client -> (phút, số lần)

    def allow(self, client: str) -> bool:
        if self.per_minute <= 0:
            return True
        now_min = int(time.time() // 60)
        with self._lock:
            window, count = self._hits.get(client, (now_min, 0))
            if window != now_min:
                window, count = now_min, 0
            count += 1
            self._hits[client] = (window, count)
            return count <= self.per_minute


# --- FastAPI dependencies -----------------------------------------------------

_rate_limiter = RateLimiter(int(os.getenv("RATE_LIMIT_PER_MINUTE", "30")))


async def require_api_key(x_api_key: str | None = Header(default=None)):
    """Nếu env API_KEY được đặt thì bắt buộc header X-API-Key khớp."""
    expected = os.getenv("API_KEY")
    if not expected:
        return  # auth tắt (môi trường nội bộ dựa vào VPN/LAN)
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="API key không hợp lệ.")


async def require_admin_key(x_admin_key: str | None = Header(default=None)):
    """Dashboard HR: ADMIN_KEY trống -> 503 (chưa cấu hình); sai/thiếu -> 401."""
    expected = os.getenv("ADMIN_KEY")
    if not expected:
        raise HTTPException(
            status_code=503, detail="Dashboard chưa được cấu hình (thiếu ADMIN_KEY)."
        )
    if not x_admin_key or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=401, detail="Admin key không hợp lệ.")


def _client_id(request: Request) -> str:
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return f"key:{api_key}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


async def rate_limit(request: Request):
    if not _rate_limiter.allow(_client_id(request)):
        raise HTTPException(status_code=429, detail="Quá nhiều yêu cầu, thử lại sau.")
