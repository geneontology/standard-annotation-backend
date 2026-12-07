"""Queue annotation QC reports and send them to workers.

`POST /admin/annotation-qc-reports` and the nightly schedule both start reports
through `QcReportStartService`. Both therefore reuse a queued report of the same
scope instead of queuing a second one.
"""

from collections.abc import Callable

from standard_annotation_backend.domain.auth import (
    AuthorizationContext,
    PermissionAction,
    authorize_role,
)
from standard_annotation_backend.domain.jobs import JobType
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.annotation_scan import queue_or_join
from standard_annotation_backend.services.job_service import Job, JobService


class QcReportStartService:
    """Start QC reports for one group or for all groups.

    Args:
        unit_of_work_factory: Opens the transaction that creates the report's job.
        dispatch: Sends a queued report to a worker after the job is committed.
    """

    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        dispatch: Callable[[Job], None],
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._dispatch = dispatch

    def start(self, context: AuthorizationContext, owning_group_id: str | None) -> Job:
        """Queue a report, or reuse the scope's queued one, and send it to a worker.

        Only a global admin may start a report. The report covers the group named
        by `owning_group_id` or, without it, all groups. If sending fails and no
        earlier send of the report succeeded, the report is returned failed with
        `dispatch_failed`. Otherwise it is returned queued.

        Args:
            context: The caller's authorization.
            owning_group_id: The group to report on, or `None` for all groups.

        Returns:
            The queued report, or the failed one if it could not be sent.

        Raises:
            PermissionDeniedError: If the caller is not an admin with global
                scope.
        """
        authorize_role(context, PermissionAction.QC_REPORT_CREATE)
        with self._unit_of_work_factory() as unit_of_work:
            queued = queue_or_join(
                unit_of_work,
                job_type=JobType.ANNOTATION_QC_REPORT,
                group_key=owning_group_id,
                requested_by=context.actor_id,
            )
            unit_of_work.commit()
        return JobService(self._unit_of_work_factory).send(
            queued, dispatch=self._dispatch
        )
