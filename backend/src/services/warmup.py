from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import desc

from ..core.config import get_settings
from ..core.database import SessionLocal
from ..models import UserBinding
from .bindings import get_plaintext_password
from .stdu_client import STDUClient


WARMUP_MAX_BINDINGS = 8
WARMUP_WORKERS = 2


def warmup_recent_bindings() -> None:
    db = SessionLocal()
    try:
        bindings = (
            db.query(UserBinding)
            .order_by(desc(UserBinding.updated_at))
            .limit(WARMUP_MAX_BINDINGS)
            .all()
        )
        payloads = [
            (binding.student_id, get_plaintext_password(binding))
            for binding in bindings
            if binding.student_id and binding.encrypted_password
        ]
    finally:
        db.close()

    if not payloads:
        return

    settings = get_settings()
    with ThreadPoolExecutor(max_workers=WARMUP_WORKERS) as executor:
        for _ in executor.map(lambda payload: warmup_binding(*payload, settings.timezone), payloads):
            pass


def warmup_binding(student_id: str, password: str, timezone: str) -> None:
    try:
        client = STDUClient(student_id, password)
        client.get_today_tomorrow_schedule(timezone)
    except Exception:
        # Warmup is opportunistic; user-facing requests still handle failures normally.
        return
