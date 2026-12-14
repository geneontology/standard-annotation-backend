// The page for one QC report: its status, its counts by group and by issue type, and
// the reference data it used. Counts link to the findings they count while the report
// keeps its findings.

import {formatTime, NOT_RECORDED} from "../common/format.mjs";
import {html, mountPage, useJson} from "../common/page.mjs";
import {
  countsScopeNote,
  findingsLink,
  findingsNote,
  formatCount,
  goRuleId,
  isReportId,
  issueTypeRows,
  noReportSentence,
  percentWithIssues,
  reportIdFromPath,
  reportSentence,
} from "./format.mjs";

const reportId = reportIdFromPath(location.pathname);

const NONE_USED = "None were used.";

/** Show a count, linked to the findings it counts when the report still keeps them. */
function linkedCount(summary, count, filters = {}) {
  const href = findingsLink(summary, count, filters);
  if (href === null) {
    return formatCount(count);
  }
  return html`<a href=${href}>${formatCount(count)}</a>`;
}

/**
 * Name an issue type by its title, preceded by a link to a GO Rule's go-site page if
 * applicable.
 */
function issueTypeName(row) {
  if (!row.link) {
    return row.title;
  }
  return html`
    <a href=${row.link} target="_blank" rel="noopener noreferrer">
      ${goRuleId(row.issueType)}
    </a>: ${row.title}`;
}

function Totals({summary}) {
  const withIssues = summary.annotations_with_issues;
  const href = findingsLink(summary, withIssues);
  const withIssuesText = html`<b>${formatCount(withIssues)}</b> with issues`;
  return html`
    <p>
      <b>${formatCount(summary.annotations_checked)}</b> annotations checked
      <br/>
      ${href === null ? withIssuesText : html`<a href=${href}>${withIssuesText}</a>`}
    </p>`;
}

function GroupTable({summary}) {
  return html`
    <table>
      <thead>
      <tr>
        <th scope="col">Group</th>
        <th scope="col" class="number">Annotations checked</th>
        <th scope="col" class="number">Annotations with issues</th>
        <th scope="col" class="number">Percent with issues</th>
      </tr>
      </thead>
      <tbody>
      ${Object.entries(summary.by_group).map(([group, counts]) => html`
        <tr key=${group}>
          <th scope="row">${group}</th>
          <td class="number">${formatCount(counts.annotations_checked)}</td>
          <td class="number">
            ${linkedCount(summary, counts.annotations_with_issues, {group})}
          </td>
          <td class="number">
            ${percentWithIssues(counts.annotations_checked, counts.annotations_with_issues)}
          </td>
        </tr>`
      )}
      </tbody>
    </table>`;
}

function IssueTypeRow({summary, groups, row}) {
  const issueType = row.issueType;
  const total = summary.by_issue_type[issueType];
  // The API lists findings only for the issue types it names. The counts of a type it
  // doesn't name, such as one from an older release, therefore have no links.
  const countText = (count, filters) => (
    row.listed ? linkedCount(summary, count, filters) : formatCount(count)
  );
  return html`
    <tr>
      <th scope="row">${issueTypeName(row)}</th>
      <td class="number">${countText(total, {issueType})}</td>
      ${groups.map((group) => {
        const count = summary.by_group[group].by_issue_type[issueType] ?? 0;
        return html`
          <td class="number" key=${group}>${countText(count, {issueType, group})}</td>`;
      })}
    </tr>`;
}

function IssueTypeTable({summary, issueTypes}) {
  const groups = Object.keys(summary.by_group);
  const rows = issueTypeRows(summary.by_issue_type, issueTypes);
  return html`
    <div class="table-scroll">
      <table>
        <thead>
        <tr>
          <th scope="col">Issue type</th>
          <th scope="col" class="number">Total</th>
          ${groups.map((group) => html`
            <th scope="col" class="number" key=${group}>${group}</th>`
          )}
        </tr>
        </thead>
        <tbody>
        ${rows.map((row) => html`
          <${IssueTypeRow}
              key=${row.issueType}
              summary=${summary}
              groups=${groups}
              row=${row}
          />`
        )}
        </tbody>
      </table>
    </div>`;
}

function OntologyTable({ontologies}) {
  return html`
    <table>
      <thead>
      <tr>
        <th scope="col">Ontology</th>
        <th scope="col">Document version</th>
        <th scope="col">Source revision</th>
        <th scope="col">Snapshot ID</th>
      </tr>
      </thead>
      <tbody>
      ${ontologies.map((use) => html`
        <tr key=${use.ontology_key}>
          <th scope="row">${use.ontology_key}</th>
          <td>${use.document_version ?? NOT_RECORDED}</td>
          <td>${use.source_revision ?? NOT_RECORDED}</td>
          <td>${use.version_id}</td>
        </tr>`)}
      </tbody>
    </table>`;
}

function CatalogTable({catalogs}) {
  return html`
    <table>
      <thead>
      <tr>
        <th scope="col">Entity source</th>
        <th scope="col">Snapshot ID</th>
      </tr>
      </thead>
      <tbody>
      ${catalogs.map((use) => html`
        <tr key=${use.source_key}>
          <th scope="row">${use.source_key}</th>
          <td>${use.snapshot_id}</td>
        </tr>`)}
      </tbody>
    </table>`;
}

function ReferenceSet({set}) {
  return html`
    <dl>
      <dt>Ontologies</dt>
      <dd>
        ${set.ontologies.length > 0
            ? html`
              <${OntologyTable} ontologies=${set.ontologies}/>`
            : NONE_USED}
      </dd>
      <dt>go-site revision</dt>
      <dd>${set.go_site_revision ?? NOT_RECORDED}</dd>
      <dt>Entity catalogs</dt>
      <dd>
        ${set.entity_catalogs.length > 0
            ? html`
              <${CatalogTable} catalogs=${set.entity_catalogs}/>`
            : NONE_USED}
      </dd>
    </dl>`;
}

function ReferenceData({summary}) {
  if (summary.status !== "succeeded") {
    return html`<p>A report records the reference data it used once it succeeds.</p>`;
  }
  const sets = summary.reference_data;
  let introduction = null;
  if (sets.length === 0) {
    introduction = html`
      <p>The report had no annotations to check, so it used no reference data.</p>`;
  } else if (sets.length > 1) {
    introduction = html`
      <p>
        The report used ${sets.length} sets of reference data. They are listed in the
        order the report first used them.
      </p>`;
  }
  return html`
    <dl>
      <dt>SABE version</dt>
      <dd>${summary.sabe_version ?? NOT_RECORDED}</dd>
      <dt>Standard Annotation schema version</dt>
      <dd>${summary.schema_version ?? NOT_RECORDED}</dd>
    </dl>
    ${introduction}
    ${sets.map((set, index) => html`
      <section key=${index}>
        ${sets.length > 1 && html`<h3>Set ${index + 1}</h3>`}
        <${ReferenceSet} set=${set}/>
      </section>`)}`;
}

function Report({grant, grantId, onOutcome}) {
  const result = useJson(
    [
      `/reports/annotation-qc/${encodeURIComponent(reportId)}`,
      "/reports/annotation-qc/issue-types",
    ],
    {grantId, onOutcome},
  );

  if (result.state === "loading") {
    return html`<p>Loading the report…</p>`;
  }
  if (result.state === "error") {
    return html`<p class="error" role="alert">${result.message}</p>`;
  }
  const [summary, issueTypes] = result.payloads;
  const hasGroups = Object.keys(summary.by_group).length > 0;
  const hasIssues = Object.keys(summary.by_issue_type).length > 0;
  const note = findingsNote(summary);
  const scopeNote = countsScopeNote(grant, summary);
  return html`
    <p>${reportSentence(summary, formatTime)}</p>
    ${scopeNote && html`<p>${scopeNote}</p>`}
    <${Totals} summary=${summary}/>
      ${hasGroups && html`
        <h2>By group</h2>
        <${GroupTable} summary=${summary}/>`
      }
      ${hasIssues && html`
        <h2>By issue type and group</h2>
        ${note && html`<p>${note}</p>`}
        <${IssueTypeTable} summary=${summary} issueTypes=${issueTypes.items}/>`
      }
      <h2>Reference data</h2>
      <${ReferenceData} summary=${summary}/>
  `;
}

function NoReport() {
  return html`<p class="error" role="alert">${noReportSentence(reportId)}</p>`;
}

mountPage(isReportId(reportId) ? Report : NoReport, {title: "QC report", grantChoice: true});
