// The report list page: QC reports newest first, one API page of them at a time.

import {html, mountPage, useJson} from "./page.mjs";
import {
  findingsAvailabilityText, formatTime, reportListUrl, reportUrl, withQuery,
} from "./format.mjs";
import {reportScope} from "./session.mjs";

function ReportTable({reports}) {
  return html`
    <table>
      <thead>
        <tr>
          <th scope="col">Created</th>
          <th scope="col">Scope</th>
          <th scope="col">Status</th>
          <th scope="col">Completed</th>
          <th scope="col">Requested by</th>
          <th scope="col">Findings</th>
        </tr>
      </thead>
      <tbody>
        ${reports.map((report) => html`
          <tr key=${report.report_id}>
            <td><a href=${reportUrl(report.report_id)}>${formatTime(report.created_at)}</a></td>
            <td>${reportScope(report)}</td>
            <td>${report.status}</td>
            <td>${report.completed_at ? formatTime(report.completed_at) : "Not yet"}</td>
            <td>${report.requested_by}</td>
            <td>${findingsAvailabilityText(report.findings_available)}</td>
          </tr>`)}
      </tbody>
    </table>`;
}

function Paging({cursor, nextCursor}) {
  if (!cursor && !nextCursor) {
    return null;
  }
  return html`
    <p class="paging">
      ${cursor && html`<a href=${reportListUrl()}>Newest reports</a>`}
      ${nextCursor && html`<a href=${reportListUrl(nextCursor)}>Older reports</a>`}
    </p>`;
}

function ReportList({grantId, onSignedOut, onGrantRejected}) {
  const cursor = new URLSearchParams(location.search).get("cursor") || null;
  const result = useJson(
    [withQuery("/reports/annotation-qc", {cursor})],
    grantId,
    {onSignedOut, onGrantRejected},
  );

  if (result.state === "loading") {
    return html`<p>Loading reports…</p>`;
  }
  if (result.state === "error") {
    return html`<p class="error" role="alert">${result.message}</p>`;
  }
  const [page] = result.payloads;
  return html`
    ${page.items.length > 0
      ? html`<${ReportTable} reports=${page.items} />`
      : html`<p>There are no reports to show.</p>`}
    <${Paging} cursor=${cursor} nextCursor=${page.next_cursor} />`;
}

mountPage(ReportList, {title: "QC reports"});
