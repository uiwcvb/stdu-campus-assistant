from sqlalchemy.orm import Session

from ..models import FeedbackEntry


def create_feedback(db: Session, openid: str, content: str) -> FeedbackEntry:
    entry = FeedbackEntry(openid=openid, content=content)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
