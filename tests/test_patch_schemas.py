import pytest
from pydantic import ValidationError

from app.schemas.organization import OrganizationUpdate
from app.schemas.project import ProjectUpdate


@pytest.mark.parametrize(
    "schema",
    [OrganizationUpdate, ProjectUpdate],
)
def test_organization_and_project_updates_require_a_changed_field(schema) -> None:
    with pytest.raises(ValidationError):
        schema(expected_version=1)


@pytest.mark.parametrize(
    ("field", "schema"),
    [
        ("name", OrganizationUpdate),
        ("slug", OrganizationUpdate),
        ("name", ProjectUpdate),
        ("key", ProjectUpdate),
    ],
)
def test_patch_rejects_null_non_nullable_fields(field, schema) -> None:
    with pytest.raises(ValidationError):
        schema(expected_version=1, **{field: None})


def test_project_update_can_clear_description() -> None:
    update = ProjectUpdate(expected_version=1, description=None)

    assert update.model_fields_set == {"expected_version", "description"}
