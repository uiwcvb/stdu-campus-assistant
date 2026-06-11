from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..services.bindings import get_binding, get_plaintext_password
from ..services.stdu_client import STDUClient


def client_from_openid(db: Session, openid: str) -> STDUClient:
    binding = get_binding(db, openid)
    if binding is None:
        raise HTTPException(status_code=404, detail="Binding not found")
    return STDUClient(binding.student_id, get_plaintext_password(binding))
