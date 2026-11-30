"""The result of validating an itinerary against budget, time, weather and data rules."""

from pydantic import Field

from travel_planner.domain.common import DomainModel, NonEmptyStr, Severity


class ValidationIssue(DomainModel):
    """One problem found during validation."""

    code: NonEmptyStr
    """Stable machine-readable code, e.g. ``over_budget`` or ``unknown_place_id``."""

    message: str = Field(min_length=1, max_length=1000)
    severity: Severity
    day_number: int | None = Field(default=None, ge=1)


class ValidationResult(DomainModel):
    """All issues found. The plan is valid when there is no ``error``-severity issue."""

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not any(issue.severity is Severity.ERROR for issue in self.issues)

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity is Severity.ERROR)
