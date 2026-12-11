"""Run and read annotation QC reports.

A QC report validates every active annotation in its scope, which is either all
groups or one owning group, with the same checks that client writes use. It
stores one finding for each annotation with issues. It reads annotations in
batches without locking them, so an annotation edited during the run may be
checked as it was before or after the edit. Each batch is checked against the
reference data snapshots (the stored versions of ontologies, GO Rule data, and
entity catalogs) that are active when the batch is read, and the report records
every set of versions its batches used.
"""

from collections import Counter
from dataclasses import dataclass, field, replace
from uuid import UUID

from standard_annotation_backend.domain.auth import (
    AuthorizationContext,
    PermissionAction,
    authorize_role,
)
from standard_annotation_backend.domain.jobs import (
    JobStatus,
    JobType,
    ProgressReporter,
    scan_groups,
)
from standard_annotation_backend.domain.ontology import OntologyCatalog
from standard_annotation_backend.domain.pagination import CursorKind, PageRequest
from standard_annotation_backend.domain.qc_reports import (
    ISSUE_TYPES,
    STORED_QC_REPORT_RESULT,
    STORED_VALIDATION_ISSUE,
    IssueTypeEntry,
    QcFinding,
    QcGroupCounts,
    QcReportFindingsExpiredError,
    QcReportNotCompletedError,
    QcReportNotFoundError,
    QcReportResult,
    issue_types_of,
)
from standard_annotation_backend.domain.schema_artifacts import SCHEMA_PACKAGE_VERSION
from standard_annotation_backend.persistence.models import (
    JobRecord,
    QcReportFindingRecord,
)
from standard_annotation_backend.persistence.unit_of_work import (
    SqlAlchemyUnitOfWork,
    UnitOfWorkFactory,
)
from standard_annotation_backend.services.annotation_scan import (
    ReferenceDataLog,
    ScanOutcome,
)
from standard_annotation_backend.services.annotation_validator import (
    AnnotationValidator,
    Candidate,
)
from standard_annotation_backend.services.job_service import Job, job_from_record
from standard_annotation_backend.services.pagination import ResultPage
from standard_annotation_backend.services.resource_authorization import (
    ownership_scope,
)
from standard_annotation_backend.version import get_application_version

_BATCH_SIZE = 500


class QcReportScan:
    """Validate every active annotation a report covers, and store its findings.

    `QcReportScan` is the annotation scan for `annotation_qc_report` jobs (see
    `services/annotation_scan.py`).

    Args:
        unit_of_work_factory: Opens the transactions for reading and storing.
        ontologies: The configured ontologies and the identifier prefixes each owns.
    """

    def __init__(
        self, unit_of_work_factory: UnitOfWorkFactory, ontologies: OntologyCatalog
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._ontologies = ontologies
        self._validator = AnnotationValidator(ontologies)

    @property
    def job_type(self) -> JobType:
        """Return `annotation_qc_report`."""
        return JobType.ANNOTATION_QC_REPORT

    @property
    def failure_message(self) -> str:
        """Return "QC report failed"."""
        return "QC report failed"

    def prepare(self, unit_of_work: SqlAlchemyUnitOfWork, job: Job) -> None:
        """Delete findings and counts an earlier attempt of this report stored."""
        unit_of_work.qc_reports.clear(job.job_id)

    def execute(
        self, job: Job, group_key: str | None, report: ProgressReporter
    ) -> ScanOutcome:
        """Validate every active annotation of `group_key`, or of all groups."""
        result = self._check(job, group_key, report)
        return ScanOutcome(result=result.to_job_result(), counts=_progress(result))

    def finalize(self, unit_of_work: SqlAlchemyUnitOfWork, job: Job) -> None:
        """Delete the findings of older reports covering the same groups.

        This runs in the transaction that records the report's success, so
        readers move from the older findings to the newer ones in one step.
        """
        unit_of_work.qc_reports.expire_findings_of_older_reports(
            job.job_id, dict(job.parameters)
        )

    def cleanup(self, unit_of_work: SqlAlchemyUnitOfWork, job: Job) -> None:
        """Delete the findings and counts of a failed report."""
        unit_of_work.qc_reports.clear(job.job_id)

    def _check(
        self, job: Job, group_key: str | None, report: ProgressReporter
    ) -> QcReportResult:
        """Validate every active annotation of the scope, batch by batch."""
        checked = 0
        with_issues = 0
        reference_data = ReferenceDataLog()
        # Resolved before the first batch, so a scope with no annotations still
        # fails when reference data is missing. Nothing is checked against this
        # set, so it is not recorded.
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.snapshots.resolve(self._ontologies)
        after: UUID | None = None
        while True:
            with self._unit_of_work_factory() as unit_of_work:
                records = unit_of_work.annotations.list_active_after(
                    after, owning_group_id=group_key, limit=_BATCH_SIZE
                )
                if not records:
                    break
                after = records[-1].annotation_id
                snapshots = unit_of_work.snapshots.resolve(self._ontologies)
                reference_data.record(unit_of_work, snapshots)
                creators = unit_of_work.annotations.creators(
                    [record.annotation_id for record in records]
                )
                results = self._validator.check(
                    unit_of_work,
                    [
                        Candidate(record.annotation_data, record.annotation_id)
                        for record in records
                    ],
                    snapshots=snapshots,
                    include_report_only=True,
                )
                findings = [
                    QcFinding(
                        annotation_id=record.annotation_id,
                        annotation_version=record.current_version,
                        owning_group_id=record.owning_group_id,
                        # Every annotation has a first version; the default
                        # only keeps the type a string.
                        created_by=creators.get(record.annotation_id, ""),
                        issues=result.issues,
                        issue_types=issue_types_of(result.stage, result.issues),
                    )
                    for record, result in zip(records, results, strict=True)
                    if result.issues
                ]
                unit_of_work.qc_reports.record_batch(
                    job.job_id,
                    findings,
                    Counter(record.owning_group_id for record in records),
                )
                unit_of_work.commit()
            checked += len(records)
            with_issues += len(findings)
            report(
                "checking",
                {
                    "annotations_checked": checked,
                    "annotations_with_issues": with_issues,
                },
            )
        return QcReportResult(
            owning_group_id=group_key,
            annotations_checked=checked,
            annotations_with_issues=with_issues,
            reference_data=reference_data.versions(),
            sabe_version=get_application_version(),
            schema_version=SCHEMA_PACKAGE_VERSION,
        )


def _progress(result: QcReportResult) -> dict[str, int]:
    """Return a report's counts in job-progress form."""
    return {
        "annotations_checked": result.annotations_checked,
        "annotations_with_issues": result.annotations_with_issues,
    }


@dataclass(frozen=True, slots=True)
class QcReportSummary:
    """Describe a report as one reader may see it.

    Counts cover only the groups the reader may see: their own group, or every
    group for a reader with global scope. While a report runs, its counts are
    those recorded so far.

    Attributes:
        job: The report's job.
        owning_group_id: The group the report covers, or `None` for all groups.
        annotations_checked: Annotations validated, in the visible groups.
        annotations_with_issues: Annotations with at least one issue, in the
            visible groups.
        by_issue_type: The number of visible annotations with each issue type,
            keyed by issue type value.
        by_group: The counts of each visible group, including each group's
            counts by issue type.
        findings_available: Whether the report succeeded and no later report of
            its scope has replaced its findings.
        result: The stored result once the report has succeeded, otherwise
            `None`.
    """

    job: Job
    owning_group_id: str | None
    annotations_checked: int
    annotations_with_issues: int
    by_issue_type: dict[str, int] = field(default_factory=dict)
    by_group: dict[str, QcGroupCounts] = field(default_factory=dict)
    findings_available: bool = False
    result: QcReportResult | None = None


@dataclass(frozen=True, slots=True)
class QcReportListing:
    """Describe one report in a list of reports.

    Attributes:
        job: The report's job.
        owning_group_id: The group the report covers, or `None` for all groups.
        findings_available: Whether the report succeeded and no later report of
            its scope has replaced its findings.
    """

    job: Job
    owning_group_id: str | None
    findings_available: bool


class QcReportService:
    """Read QC reports within each caller's scope.

    Args:
        unit_of_work_factory: Opens transactions.
    """

    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def list(
        self,
        context: AuthorizationContext,
        *,
        status: JobStatus | None,
        page: PageRequest,
    ) -> ResultPage[QcReportListing]:
        """Return one page of the reports covering the caller's group, newest first.

        A global reader sees every report. Other readers see all-groups reports
        and their own group's reports. Reports created at the same moment are
        listed larger job ID first.

        Raises:
            InvalidCursorError: If the cursor is not one this list returned.
            PermissionDeniedError: If the caller's authorization cannot read
                reports.
        """
        authorize_role(context, PermissionAction.QC_REPORT_READ)
        group = ownership_scope(context).owning_group_id
        after = page.after(CursorKind.QC_REPORTS)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.use_read_only_snapshot()
            records = unit_of_work.qc_reports.list_reports(
                covering_group=group,
                status=status,
                after=after,
                limit=page.limit,
                include_total=page.include_total,
            )
            superseded = unit_of_work.qc_reports.superseded(
                [record.job_id for record in records.items]
            )
            return ResultPage.from_page(
                records,
                lambda record: _listing(record, superseded),
                limit=page.limit,
                kind=CursorKind.QC_REPORTS,
            )

    def issue_types(self, context: AuthorizationContext) -> tuple[IssueTypeEntry, ...]:
        """Return every issue type a report counts, in catalog order.

        Raises:
            PermissionDeniedError: If the caller's authorization cannot read
                reports.
        """
        authorize_role(context, PermissionAction.QC_REPORT_READ)
        return ISSUE_TYPES

    def summary(
        self, context: AuthorizationContext, report_id: UUID
    ) -> QcReportSummary:
        """Return a report's status, versions, and counts for the caller's groups.

        Raises:
            QcReportNotFoundError: If `report_id` names no QC report.
            PermissionDeniedError: If the caller's authorization cannot read
                reports.
        """
        authorize_role(context, PermissionAction.QC_REPORT_READ)
        group = ownership_scope(context).owning_group_id
        with self._unit_of_work_factory() as unit_of_work:
            job = _report(unit_of_work, report_id)
            groups = unit_of_work.qc_reports.group_counts(report_id, group)
            issues = unit_of_work.qc_reports.issue_counts(report_id, group)
            group_issues = unit_of_work.qc_reports.issue_counts_by_group(
                report_id, group
            )
            findings_available = (
                job.status is JobStatus.SUCCEEDED
                and report_id not in unit_of_work.qc_reports.superseded([report_id])
            )
        groups = {
            key: replace(counts, by_issue_type=group_issues.get(key, {}))
            for key, counts in groups.items()
        }
        return QcReportSummary(
            job=job,
            owning_group_id=scan_groups(job.parameters),
            annotations_checked=sum(
                counts.annotations_checked for counts in groups.values()
            ),
            annotations_with_issues=sum(
                counts.annotations_with_issues for counts in groups.values()
            ),
            by_issue_type=issues,
            by_group=groups,
            findings_available=findings_available,
            result=(
                STORED_QC_REPORT_RESULT.load(job.result)
                if job.status is JobStatus.SUCCEEDED and job.result is not None
                else None
            ),
        )

    def findings(
        self,
        context: AuthorizationContext,
        report_id: UUID,
        *,
        issue_type: str | None,
        owning_group_id: str | None,
        page: PageRequest,
        include_annotation: bool = False,
    ) -> ResultPage[QcFinding]:
        """Return one page of a report's findings within the caller's ownership scope.

        A caller with `self` scope sees findings only for the annotations they
        created in their group, a caller with `group` scope sees their group's
        findings, and a caller with `global` scope sees every finding. A group
        filter outside the caller's scope returns an empty page.

        Args:
            context: The caller's authorization.
            report_id: The report.
            issue_type: Only findings with an issue of this type, if given.
            owning_group_id: Only this group's findings, if given.
            page: The page size, the cursor to continue from, and whether to
                count every finding.
            include_annotation: Whether to also return each finding's
                annotation as it was checked, which is the stored data of the
                checked version. It is `None` when that version no longer
                exists.

        Raises:
            InvalidCursorError: If the cursor is not one this list returned.
            QcReportNotFoundError: If `report_id` names no QC report.
            QcReportNotCompletedError: If the report has not succeeded.
            QcReportFindingsExpiredError: If a newer report of the same scope
                has replaced its findings.
            PermissionDeniedError: If the caller's authorization cannot read
                reports.
        """
        authorize_role(context, PermissionAction.QC_REPORT_READ)
        scope = ownership_scope(context)
        after = page.after(CursorKind.QC_FINDINGS)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.use_read_only_snapshot()
            job = _report(unit_of_work, report_id)
            if job.status is not JobStatus.SUCCEEDED or job.completed_at is None:
                raise QcReportNotCompletedError(report_id)
            if scope.owning_group_id is not None and owning_group_id not in (
                None,
                scope.owning_group_id,
            ):
                # A filter for a group outside the caller's scope matches nothing.
                records = None
            else:
                records = unit_of_work.qc_reports.findings_page(
                    report_id,
                    owning_group_id=scope.owning_group_id or owning_group_id,
                    created_by=scope.created_by,
                    issue_type=issue_type,
                    after=after,
                    limit=page.limit,
                    include_total=page.include_total,
                )
            # A newer report deletes these findings and records its success in
            # one commit. The page and this check read one transaction
            # snapshot. If that commit came before the transaction snapshot,
            # the page misses the findings and this check sees the newer
            # report. If it came after, neither read sees it.
            if unit_of_work.qc_reports.has_newer_report(
                report_id, dict(job.parameters), job.completed_at
            ):
                raise QcReportFindingsExpiredError(report_id)
            if records is None:
                return ResultPage.empty(
                    limit=page.limit, include_total=page.include_total
                )
            result = ResultPage.from_page(
                records,
                _finding,
                limit=page.limit,
                kind=CursorKind.QC_FINDINGS,
            )
            if not include_annotation:
                return result
            data = unit_of_work.annotations.version_data(
                [(item.annotation_id, item.annotation_version) for item in result.items]
            )
            return replace(
                result,
                items=tuple(
                    replace(
                        item,
                        annotation=data.get(
                            (item.annotation_id, item.annotation_version)
                        ),
                        annotation_loaded=True,
                    )
                    for item in result.items
                ),
            )


def _report(unit_of_work: SqlAlchemyUnitOfWork, report_id: UUID) -> Job:
    """Return a QC report's job, treating any other job as missing."""
    record = unit_of_work.jobs.get(report_id)
    if record is None or record.job_type is not JobType.ANNOTATION_QC_REPORT:
        raise QcReportNotFoundError(report_id)
    return job_from_record(record)


def _listing(record: JobRecord, superseded: set[UUID]) -> QcReportListing:
    """Build a list entry from a report's job record."""
    job = job_from_record(record)
    return QcReportListing(
        job=job,
        owning_group_id=scan_groups(job.parameters),
        findings_available=(
            job.status is JobStatus.SUCCEEDED and job.job_id not in superseded
        ),
    )


def _finding(record: QcReportFindingRecord) -> QcFinding:
    """Build a finding from its stored row.

    Raises:
        StoredDataError: If a stored issue does not have the issue shape.
    """
    return QcFinding(
        annotation_id=record.annotation_id,
        annotation_version=record.annotation_version,
        owning_group_id=record.owning_group_id,
        created_by=record.created_by,
        issues=tuple(STORED_VALIDATION_ISSUE.load(issue) for issue in record.issues),
        issue_types=tuple(record.issue_types),
    )
