from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..core.crypto import decrypt_secret, encrypt_secret
from ..models import UserBinding


settings = get_settings()


def upsert_binding(db: Session, openid: str, student_id: str, password: str) -> UserBinding:
    binding = db.query(UserBinding).filter(UserBinding.openid == openid).first()
    encrypted_password = encrypt_secret(password, settings.secret_key)
    if binding is None:
        binding = UserBinding(
            openid=openid,
            student_id=student_id,
            encrypted_password=encrypted_password,
        )
        db.add(binding)
    else:
        binding.student_id = student_id
        binding.encrypted_password = encrypted_password
    db.commit()
    db.refresh(binding)
    return binding


def get_binding(db: Session, openid: str) -> UserBinding | None:
    return db.query(UserBinding).filter(UserBinding.openid == openid).first()


def get_plaintext_password(binding: UserBinding) -> str:
    return decrypt_secret(binding.encrypted_password, settings.secret_key)


def delete_binding(db: Session, openid: str) -> bool:
    binding = get_binding(db, openid)
    if binding is None:
        return False
    db.delete(binding)
    db.commit()
    return True
