"""运行环境。公开体验与本地开发默认使用不同的数据库。"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = os.getenv("NAIL_DEMO") == "1"
SECURE = os.getenv("NAIL_SECURE_COOKIE") == "1"
DB = Path(os.getenv("NAIL_DB") or ROOT / "data" / ("experience.db" if DEMO else "nail.db"))
OWNER_PASSWORD = os.getenv("NAIL_OWNER_PASSWORD", "")
SESSION_TTL = timedelta(days=1 if DEMO else 7)
COOKIE_PATH = os.getenv("NAIL_COOKIE_PATH", "/")
SHOP_ZONE = timezone(timedelta(hours=8))


def demo_password():
    return os.getenv("NAIL_DEMO_PASSWORD") or "Demo12345!"


def now():
    # API、时段、取消窗口和账本一律按门店北京时间，独立于服务器所在时区。
    return datetime.now(SHOP_ZONE).replace(tzinfo=None, microsecond=0)


def timestamp():
    return now().isoformat()
