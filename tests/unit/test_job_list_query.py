"""Verify how the job list query turns request parameters into job filters."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from standard_annotation_backend.api.models import JobListQuery
from standard_annotation_backend.domain.jobs import JobFilters, JobStatus, JobType

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def test_months_and_years_count_as_30_and_365_days() -> None:
    """A month is 30 days and a year is 365 days."""
    query = JobListQuery.model_validate(
        {"created_after": "P1M", "created_before": "P1Y"}
    )

    filters = query.to_filters(NOW)

    assert filters.created_after == NOW - timedelta(days=30)
    assert filters.created_before == NOW - timedelta(days=365)


def test_every_filter_maps_to_its_job_filter() -> None:
    """Each query parameter sets its matching `JobFilters` field and no other."""
    queued_by = UUID("11111111-1111-4111-8111-111111111111")
    query = JobListQuery.model_validate(
        {
            "status": ["failed", "succeeded"],
            "job_type": ["ontology_refresh", "term_replacement"],
            "source_key": "go",
            "group_key": "http://informatics.jax.org",
            "requested_by": "curator",
            "queued_by": str(queued_by),
            "created_after": "2026-12-01T01:00:00Z",
            "created_before": "2026-12-02T02:00:00+02:00",
            "completed_after": "2026-12-03T03:00:00-05:00",
            "completed_before": "2026-12-04T04:00:00+05:30",
        }
    )

    assert query.to_filters(NOW) == JobFilters(
        statuses=frozenset({JobStatus.FAILED, JobStatus.SUCCEEDED}),
        job_types=frozenset({JobType.ONTOLOGY_REFRESH, JobType.TERM_REPLACEMENT}),
        source_key="go",
        group_key="http://informatics.jax.org",
        requested_by="curator",
        queued_by=queued_by,
        created_after=datetime(2026, 12, 1, 1, tzinfo=UTC),
        created_before=datetime(2026, 12, 2, 0, tzinfo=UTC),
        completed_after=datetime(2026, 12, 3, 8, tzinfo=UTC),
        completed_before=datetime(2026, 12, 3, 22, 30, tzinfo=UTC),
    )
