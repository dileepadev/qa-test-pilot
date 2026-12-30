"""The answer key: every bug planted in the sample API.

Each bug has a switch of its own. A scenario that passes with every bug off and
fails with one bug on has detected that bug, and nobody has to judge whether it did.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PlantedBug:
    """One place where the sample API does not do what its document says."""

    id: str
    operation_id: str
    kind: Literal["implementation", "specification"]
    description: str


PLANTED_BUGS: tuple[PlantedBug, ...] = (
    PlantedBug(
        id="duplicate-email",
        operation_id="createUser",
        kind="implementation",
        description="A second user with the same email is created with 201 instead of 409.",
    ),
    PlantedBug(
        id="email-not-validated",
        operation_id="createUser",
        kind="implementation",
        description="Any string is accepted as an email, although the schema says format: email.",
    ),
    PlantedBug(
        id="missing-user-is-200",
        operation_id="getUser",
        kind="implementation",
        description="An unknown user returns 200 with a null body instead of 404.",
    ),
    PlantedBug(
        id="second-delete-is-204",
        operation_id="deleteUser",
        kind="implementation",
        description="Deleting a user that is not there returns 204 instead of 404.",
    ),
    PlantedBug(
        id="limit-not-checked",
        operation_id="listUsers",
        kind="implementation",
        description="A limit outside 1 to 100 is accepted instead of returning 422.",
    ),
    PlantedBug(
        id="quantity-not-checked",
        operation_id="createOrder",
        kind="implementation",
        description="A quantity outside 1 to 100 is accepted instead of returning 422.",
    ),
    PlantedBug(
        id="total-is-a-string",
        operation_id="getOrder",
        kind="implementation",
        description='The total comes back as a string ("19.98") instead of a number.',
    ),
    PlantedBug(
        id="undocumented-400",
        operation_id="createOrder",
        kind="specification",
        description="An order for an unknown user returns 400, which the document never mentions.",
    ),
)

ALL_BUG_IDS: frozenset[str] = frozenset(bug.id for bug in PLANTED_BUGS)
