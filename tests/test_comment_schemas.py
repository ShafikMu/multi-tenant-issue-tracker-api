import pytest
from pydantic import ValidationError

from app.schemas.comment import CommentCreate, CommentUpdate


def test_comment_create_rejects_whitespace() -> None:
    with pytest.raises(ValidationError):
        CommentCreate(body="   ")


def test_comment_update_rejects_whitespace() -> None:
    with pytest.raises(ValidationError):
        CommentUpdate(body="   ", expected_version=1)


def test_comment_update_requires_expected_version() -> None:
    with pytest.raises(ValidationError):
        CommentUpdate(body="Updated comment")
