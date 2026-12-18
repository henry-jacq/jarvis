"""FastAPI dependencies shared by the REST routers."""

from collections.abc import Iterator

from fastapi import Depends
from sqlalchemy.orm import Session

from jarvis.engine.facade import Jarvis
from jarvis.kernel.db import get_db


def get_jarvis(db: Session = Depends(get_db)) -> Iterator[Jarvis]:
    """The facade over this request's database session."""
    yield Jarvis(db)
