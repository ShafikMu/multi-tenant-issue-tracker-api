import pytest
from pydantic import ValidationError

from app.schemas.issue import IssueUpdate


def test_issue_update_requires_at_least_one_field() -> None:
    with pytest.raises(ValidationError):
        IssueUpdate(expected_version=1)


@pytest.mark.parametrize("field", ["title", "status", "priority"])
def test_issue_update_rejects_null_non_nullable_fields(field: str) -> None:
    with pytest.raises(ValidationError):
        IssueUpdate(expected_version=1, **{field: None})


def test_issue_update_can_clear_description_and_assignee() -> None:
    update = IssueUpdate(
        expected_version=1,
        description=None,
        assignee_id=None,
    )

    assert update.model_dump(
        exclude={"expected_version"},
        exclude_unset=True,
    ) == {"description": None, "assignee_id": None}
