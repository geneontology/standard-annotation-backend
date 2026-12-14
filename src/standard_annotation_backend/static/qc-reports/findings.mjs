// The findings page of one QC report: one table row per annotation with issues,
// showing the annotation ID, then its issues, then the annotation as it was checked. A plain form filters the
// findings by issue type and group, and links page through them.

import {formatTime} from "../common/format.mjs";
import {html, mountPage, useJson} from "../common/page.mjs";
import {
  annotationCells,
  filtersPhrase,
  findingsApiPath,
  findingsErrorText,
  findingsFilters,
  findingsPaging,
  findingsTotal,
  goRuleId,
  groupChoices,
  isReportId,
  issueText,
  issueTypeChoices,
  noReportSentence,
  reportErrorText,
  reportIdFromPath,
  reportUrl,
} from "./format.mjs";

const reportId = reportIdFromPath(location.pathname);
const filters = findingsFilters(location.search);

const SELF_SCOPE_NOTE = "These findings cover only annotations you created.";

// The columns `annotationCells` fills, in order. They follow the annotation ID and
// Issues columns, so that the issues are visible without scrolling sideways.
const ANNOTATION_HEADINGS = [
  "Subject",
  "Relation",
  "Term",
  "Evidence",
  "References",
  "With/from",
  "Extensions",
  "Date",
  "Assigned by",
];

function FilterForm({issueTypes, groups}) {
  return html`
    <form method="get" class="filters">
      <label>
        Issue type
        <select name="issue_type" value=${filters.issueType ?? ""}>
          <option value="">All</option>
          ${issueTypes.map((choice) => html`
            <option
                key=${choice.issueType}
                value=${choice.issueType}
            >
              ${choice.issueType.startsWith("gorule_") && (goRuleId(choice.issueType) + ": ")}
              ${choice.title}
            </option>`
          )}
        </select>
      </label>
      <label>
        Group
        <select name="group" value=${filters.group ?? ""}>
          <option value="">All</option>
          ${groups.map((group) => html`
            <option key=${group} value=${group}>${group}</option>`
          )}
        </select>
      </label>
      <button type="submit">Show findings</button>
    </form>`;
}

/** Show one cell of an annotation. A list shows each value on its own line. */
function AnnotationCell({value}) {
  if (Array.isArray(value)) {
    return html`
      <td>
        <ul class="values">
          ${value.map((entry, index) => html`
            <li key=${index} class="nowrap">${entry}</li>`)}
        </ul>
      </td>`;
  }
  return html`
    <td class="nowrap">${value}</td>`;
}

function FindingRow({finding, titles}) {
  const cells = annotationCells(finding.annotation);
  return html`
    <tr>
      <th scope="row" class="nowrap">${finding.annotation_id}</th>
      <td class="issues">
        <ul>
          ${finding.issues.map((issue, index) => html`
            <li key=${index}>${issueText(issue, titles)}</li>`
          )}
        </ul>
      </td>
      ${cells === null
          ? html`
            <td colspan=${ANNOTATION_HEADINGS.length}>
              This annotation no longer exists.
            </td>`
          : cells.map((value, index) => html`
            <${AnnotationCell} key=${index} value=${value}/>`)}
    </tr>`;
}

function FindingTable({findings, titles}) {
  return html`
    <div class="table-scroll">
      <table class="findings">
        <thead>
        <tr>
          <th scope="col">Annotation ID</th>
          <th scope="col">Issues</th>
          ${ANNOTATION_HEADINGS.map((heading) => html`
            <th scope="col" key=${heading}>${heading}</th>`
          )}
        </tr>
        </thead>
        <tbody>
        ${findings.map((finding) => html`
          <${FindingRow}
              key=${finding.annotation_id}
              finding=${finding}
              titles=${titles}
          />`
        )}
        </tbody>
      </table>
    </div>`;
}

function Paging({page}) {
  const paging = findingsPaging(reportId, filters, page);
  if (paging === null) {
    return null;
  }
  return html`
    <p class="paging">
      <span>${paging.position}</span>
      ${paging.firstUrl && html`<a href=${paging.firstUrl}>First page</a>`}
      ${paging.nextUrl && html`<a href=${paging.nextUrl}>Next page</a>`}
    </p>`;
}

function Findings({grant, grantId, onOutcome}) {
  const result = useJson(
    [
      `/reports/annotation-qc/${encodeURIComponent(reportId)}`,
      "/reports/annotation-qc/issue-types",
      findingsApiPath(reportId, filters),
    ],
    {grantId, onOutcome},
  );

  if (result.state === "loading") {
    return html`<p>Loading the findings…</p>`;
  }
  if (result.state === "error") {
    // Whatever went wrong, the reader can go back to the report.
    const back = html`<p><a href=${reportUrl(reportId)}>Back to the report</a></p>`;
    const reason = findingsErrorText(result.code);
    if (reason === null) {
      return html`
        <p class="error" role="alert">${reportErrorText(result, reportId)}</p>
        ${back}`;
    }
    return html`
      <p>${reason}</p>
      ${back}`;
  }
  const [summary, issueTypeList, page] = result.payloads;
  const titles = new Map(issueTypeList.items.map((entry) => [entry.issue_type, entry.title]));
  const issueTypeTitle = filters.issueType === null
    ? null
    : (titles.get(filters.issueType) ?? filters.issueType);
  const total = findingsTotal(page.total);
  return html`
    <p>
      These are the findings of the${" "}
      <a href=${reportUrl(reportId)}>report created${" "}
        ${formatTime(summary.created_at)}</a>,
    ${" "}${filtersPhrase(issueTypeTitle, filters.group)}.
    </p>
    ${grant.scope === "self" && html`<p>${SELF_SCOPE_NOTE}</p>`}
    <${FilterForm}
        issueTypes=${issueTypeChoices(issueTypeList.items, summary.by_issue_type, filters.issueType)}
        groups=${groupChoices(summary.by_group, filters.group)}
    />
    ${total && html`<p><b>${total.count}</b> ${total.words}</p>`}
    ${page.items.length > 0
        ? html`
          <${FindingTable} findings=${page.items} titles=${titles}/>`
        : html`<p>There are no findings to show.</p>`}
    <${Paging} page=${page}/>`;
}

function NoReport() {
  return html`<p class="error" role="alert">${noReportSentence(reportId)}</p>`;
}

mountPage(isReportId(reportId) ? Findings : NoReport, {
  title: "Findings",
  grantChoice: true
});
