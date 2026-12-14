// Pure helpers that build the QC report pages' links and display text. This module
// imports nothing so that Node can test it. See
// tests/javascript/qc_reports_format.test.mjs.

import {NOT_RECORDED} from "../common/format.mjs";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Add query parameters to a path, leaving out any that are null, undefined, or empty.
 *
 * Parameters keep the order given, and their values are URL-encoded.
 */
export function withQuery(path, params) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") {
      query.append(name, value);
    }
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

/** Link to the report list, at the page that `cursor` names, or else the newest. */
export function reportListUrl(cursor = null) {
  return withQuery("/qc-reports", {cursor});
}

/** Link to one report's page. */
export function reportUrl(reportId) {
  return `/qc-reports/${encodeURIComponent(reportId)}`;
}

/**
 * Read the report ID from the path of a report page or its findings page.
 *
 * The ID is whatever the path holds, decoded when it can be. The API then decides
 * whether it names a report.
 */
export function reportIdFromPath(pathname) {
  const segment = pathname.split("/")[2] ?? "";
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/**
 * Say whether a value has the shape of a report ID, which is a UUID.
 *
 * A page shows `noReportSentence` for any other value without asking the API. That
 * way, a path such as /qc-reports/issue-types is not read as a report.
 */
export function isReportId(value) {
  return UUID.test(value);
}

/** Say that no report has an ID, such as "No report has the ID issue-types." */
export function noReportSentence(reportId) {
  return `No report has the ID ${reportId}.`;
}

/**
 * Link to a report's findings page.
 *
 * `issueType` and `group` filter the findings, and `cursor` names a page of them.
 * `page` is that page's number, which the page shows. Each one is left out of the
 * link when it is not set.
 */
export function findingsUrl(reportId, {
  issueType = null,
  group = null,
  cursor = null,
  page = null,
} = {}) {
  return withQuery(`${reportUrl(reportId)}/findings`, {
    issue_type: issueType,
    group,
    cursor,
    page,
  });
}

/** Say whether a report's findings can still be read. */
export function findingsAvailabilityText(available) {
  return available ? "Available" : "No longer kept";
}

/** Describe which groups a report covers. */
export function reportScope(report) {
  return report.owning_group_id ?? "All groups";
}

/** Show a count according to the user's locale. */
export function formatCount(count) {
  return count.toLocaleString();
}

/**
 * Describe how many annotations a findings page's filters match, in plain words.
 *
 * Returns the formatted count and the words that follow it, such as "annotations with
 * issues". Returns null when `total` is 0, null, or undefined, so that a page shows no
 * totals line when there is nothing to count.
 */
export function findingsTotal(total) {
  if (!total) {
    return null;
  }
  return {
    count: formatCount(total),
    words: total === 1 ? "annotation with issues" : "annotations with issues",
  };
}

/**
 * Show what percent of the checked annotations have issues, as a whole percent.
 *
 * A percent above zero that rounds to 0 reads "less than 1%", so it is not mistaken
 * for none. Likewise, a percent that rounds to 100 but is not all of them reads "more
 * than 99%". Only a group whose every checked annotation has issues reads "100%". A
 * group with no annotations checked reads "0%".
 */
export function percentWithIssues(checked, withIssues) {
  if (checked === 0 || withIssues === 0) {
    return "0%";
  }
  if (withIssues === checked) {
    return "100%";
  }
  const percent = Math.round((withIssues * 100) / checked);
  if (percent === 0) {
    return "less than 1%";
  }
  if (percent === 100) {
    return "more than 99%";
  }
  return `${percent}%`;
}

/**
 * Describe a report in one or two plain sentences: what it checked, and its status.
 *
 * A report that is queued or running says its counts are not final. A failed report
 * gives its error. `formatTime` shows the completion time of a succeeded report.
 */
export function reportSentence(summary, formatTime) {
  const scope = summary.owning_group_id
    ? `This report checked ${summary.owning_group_id}.`
    : "This report checked all groups.";
  if (summary.status === "succeeded") {
    const time = formatTime(summary.completed_at);
    return `${scope} It succeeded at ${time}, at the request of ${summary.requested_by}.`;
  }
  if (summary.status === "failed") {
    return summary.error
      ? `${scope} It failed with the error ${summary.error}.`
      : `${scope} It failed.`;
  }
  return `${scope} It is still running, so its counts are not final.`;
}

/**
 * Say what a report page's counts cover when the reader's grant covers less than the
 * report, or return null.
 *
 * A reader sees counts only for the groups their grant covers. A `group` grant on a
 * report of all groups therefore sees only its group's counts, such as "These counts
 * cover only http://zfin.org." A `self` grant sees its whole group's counts but only
 * the findings of annotations its holder created. It gets a sentence that says both
 * things, and not the `group` grant's sentence as well.
 */
export function countsScopeNote(grant, summary) {
  if (grant.scope === "self") {
    return "These counts cover the whole group. Findings show only annotations you created.";
  }
  if (grant.scope === "group" && summary.owning_group_id === null) {
    return `These counts cover only ${grant.group_id}.`;
  }
  return null;
}

/**
 * Link a count on a report page to the findings it counts, or return null.
 *
 * A count links only when the report still keeps its findings and the count is not
 * zero. `issueType` and `group` filter the findings the link shows.
 */
export function findingsLink(summary, count, {issueType = null, group = null} = {}) {
  if (!summary.findings_available || count <= 0) {
    return null;
  }
  return findingsUrl(summary.report_id, {issueType, group});
}

const FINDINGS_NOT_KEPT = "This report's findings are no longer kept, because only the "
  + "latest report of each scope keeps its findings.";

/**
 * Explain why a succeeded report's counts do not link to findings, or return null.
 *
 * Only the latest succeeded report of each scope keeps its findings. A report that
 * has not succeeded has no findings to read, and its opening sentence already says
 * why, so it gets no explanation here.
 */
export function findingsNote(summary) {
  if (summary.status !== "succeeded" || summary.findings_available) {
    return null;
  }
  return FINDINGS_NOT_KEPT;
}

/**
 * List the issue types a report counted, each with its title and go-site link.
 *
 * Types in `issueTypes`, the API's issue-type list, come first and in its order.
 * Types the list does not name, such as those of an older release, follow in the
 * order of `counts`, titled by their own name.
 *
 * Returns objects of `{issueType, title, link, listed}`. `link` is null except for
 * GO Rules. `listed` says whether the issue-type list names the type. The API lists
 * findings only for the types it names, so only a listed type's counts can link to
 * its findings.
 */
export function issueTypeRows(counts, issueTypes) {
  const listed = issueTypes
    .filter((entry) => Object.hasOwn(counts, entry.issue_type))
    .map((entry) => ({
      issueType: entry.issue_type, title: entry.title, link: entry.link, listed: true,
    }));
  const names = new Set(listed.map((row) => row.issueType));
  const unlisted = Object.keys(counts)
    .filter((issueType) => !names.has(issueType))
    .map((issueType) => ({issueType, title: issueType, link: null, listed: false}));
  return [...listed, ...unlisted];
}

/** Name a GO Rule's issue type as go-site does, such as "GORULE:0000016". */
export function goRuleId(issueType) {
  return issueType.replace(/^gorule_/, "GORULE:");
}

/**
 * Read a findings page's filters and page from its query string.
 *
 * Returns `{issueType, group, cursor, page}`. A parameter that is missing or empty is
 * null, so the "All" choice of a filter form means no filter.
 *
 * `page` is the page number. The cursor alone decides which findings a page shows,
 * and the API can't say how many pages come before it. The page number is therefore
 * carried in the URL. A page without a cursor is the first page. A page with a cursor
 * but no whole page number of 1 or more doesn't know its number, and `page` is null.
 */
export function findingsFilters(search) {
  const params = new URLSearchParams(search);
  const cursor = params.get("cursor") || null;
  const pageText = params.get("page") ?? "";
  let page = null;
  if (cursor === null) {
    page = 1;
  } else if (/^[1-9][0-9]*$/.test(pageText)) {
    page = Number(pageText);
  }
  return {
    issueType: params.get("issue_type") || null,
    group: params.get("group") || null,
    cursor,
    page,
  };
}

/**
 * Say which page of findings this is, of how many, and link to the first and next.
 *
 * `filters` is what `findingsFilters` returns. `apiPage` is the API's page of findings,
 * with its `total`, `limit`, and `next_cursor`.
 *
 * Returns null when all the findings fit on one page. Otherwise returns
 * `{position, firstUrl, nextUrl}`, where `position` reads like "Page 2 of 5". The
 * links keep the filters. `firstUrl` is null on the first page, and `nextUrl` is null
 * on the last.
 *
 * The URL's page number can't be checked against its cursor. When the number is
 * unknown, or past the last page, `position` gives only the page count, such as
 * "5 pages". The next page's link then carries no number either.
 */
export function findingsPaging(reportId, filters, apiPage) {
  const {issueType, group, cursor} = filters;
  const nextCursor = apiPage.next_cursor;
  if (cursor === null && nextCursor === null) {
    return null;
  }
  const pages = Math.ceil(apiPage.total / apiPage.limit);
  const page = filters.page !== null && filters.page <= pages ? filters.page : null;
  let position = `Page ${page} of ${pages}`;
  if (page === null) {
    position = pages === 1 ? "1 page" : `${pages} pages`;
  }
  return {
    position,
    firstUrl: cursor === null ? null : findingsUrl(reportId, {issueType, group}),
    nextUrl: nextCursor === null
      ? null
      : findingsUrl(reportId, {
        issueType,
        group,
        cursor: nextCursor,
        page: page === null ? null : page + 1,
      }),
  };
}

/**
 * Build the API path for one page of a report's findings, each with its annotation.
 *
 * `filters` is what `findingsFilters` returns. The page's `group` filter is the API's
 * `owning_group_id`. The API also counts all matching findings, so that the page can
 * say how many pages there are. A succeeded report's findings never change, so the
 * count holds from one page to the next.
 */
export function findingsApiPath(reportId, {issueType, group, cursor}) {
  return withQuery(`/reports/annotation-qc/${encodeURIComponent(reportId)}/findings`, {
    include_annotation: "true",
    include_total: "true",
    issue_type: issueType,
    owning_group_id: group,
    cursor,
  });
}

/**
 * Describe a findings page's filters, such as
 * `for the issue type "Term is obsolete" and all groups`.
 *
 * `issueTypeTitle` and `group` are null when the page does not filter by them.
 */
export function filtersPhrase(issueTypeTitle, group) {
  const type = issueTypeTitle === null
    ? "all issue types"
    : `the issue type "${issueTypeTitle}"`;
  const where = group === null ? "all groups" : `the group ${group}`;
  return `for ${type} and ${where}`;
}

/**
 * List the issue types a findings page offers as filters.
 *
 * These are the issue types the report counted in `counts`, listed as
 * `issueTypeRows` lists them. Types in `issueTypes`, the API's issue-type list, come
 * first, and any others follow, titled by their own name. The `selected` type is
 * always offered, last when the report didn't count it, so the filter form shows the
 * filter the page is using.
 *
 * Returns objects of `{issueType, title, link, listed}`, as `issueTypeRows` does.
 */
export function issueTypeChoices(issueTypes, counts, selected) {
  const choices = issueTypeRows(counts, issueTypes);
  if (selected !== null && !choices.some((choice) => choice.issueType === selected)) {
    const entry = issueTypes.find((candidate) => candidate.issue_type === selected);
    choices.push({
      issueType: selected,
      title: entry?.title ?? selected,
      link: entry?.link ?? null,
      listed: entry !== undefined,
    });
  }
  return choices;
}

/**
 * List the groups a findings page offers as filters: the report's groups, in the
 * order of `byGroup`, followed by the `selected` group when the report has no counts
 * for it.
 */
export function groupChoices(byGroup, selected) {
  const groups = Object.keys(byGroup);
  if (selected !== null && !groups.includes(selected)) {
    groups.push(selected);
  }
  return groups;
}

/**
 * Explain why the API listed no findings, from its error code, or return null.
 *
 * Only a report that has succeeded has findings, and only the latest succeeded
 * report of each scope keeps them. Other errors have no explanation here, so the
 * page shows `reportErrorText` instead.
 */
export function findingsErrorText(code) {
  if (code === "report_findings_expired") {
    return FINDINGS_NOT_KEPT;
  }
  if (code === "report_not_completed") {
    return "This report has not succeeded, so it has no findings to show.";
  }
  return null;
}

/**
 * Show an API error on a page about one report.
 *
 * `error` holds the API's error `code` and `message`. When the API finds no report
 * with the ID, which is the code `report_not_found`, the text is `noReportSentence`.
 * It then reads the same as for an ID that is not a report ID at all. Any other error
 * shows the API's own message.
 */
export function reportErrorText(error, reportId) {
  if (error.code === "report_not_found") {
    return noReportSentence(reportId);
  }
  return error.message;
}

/**
 * Name the annotation field an issue concerns, or return null.
 *
 * The field is the last name in the issue's `location`, skipping list indexes and the
 * leading `annotation`. For example, `["annotation", "with_or_from", 0]` names
 * `with_or_from`. An issue about the whole annotation names no field.
 */
export function fieldName(location) {
  const names = location.filter((part) => typeof part === "string" && part !== "annotation");
  return names.at(-1) ?? null;
}

/** Say whether a value is missing: null, or absent from its object. */
function isMissing(value) {
  return value === null || value === undefined;
}

/** Show one value as text, or `NOT_RECORDED` when it is missing. */
function valueText(value) {
  if (isMissing(value)) {
    return NOT_RECORDED;
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

/** Show a list of values separated by commas. A value that is not a list is shown alone. */
function listText(values, itemText = valueText) {
  if (!Array.isArray(values)) {
    return valueText(values);
  }
  return values.map(itemText).join(", ");
}

// The details an issue type is known to give, each as one sentence, in this order.
const DETAIL_SENTENCES = [
  ["replaced_by", (ids) => (ids.length > 0 ? `Replaced by ${listText(ids)}.` : null)],
  ["consider", (ids) => (ids.length > 0 ? `Consider ${listText(ids)}.` : null)],
  ["primary_id", (id) => `Primary ID ${valueText(id)}.`],
  ["allowed_relations", (ids) => (
    ids.length > 0 ? `Allowed relations are ${listText(ids)}.` : "No relations are allowed."
  )],
];

/** Write an issue's details as plain sentences, in a fixed order. */
function detailSentences(details) {
  const sentences = [];
  for (const [key, sentence] of DETAIL_SENTENCES) {
    if (Object.hasOwn(details, key)) {
      const text = sentence(details[key]);
      if (text !== null) {
        sentences.push(text);
      }
    }
  }
  const known = new Set(["peer_ids", ...DETAIL_SENTENCES.map(([key]) => key)]);
  const others = Object.entries(details)
    .filter(([key]) => !known.has(key))
    .map(([key, value]) => `${key}: ${listText(value)}`);
  if (others.length > 0) {
    sentences.push(`${others.join("; ")}.`);
  }
  return sentences;
}

/** Drop a message's final period, so that text can follow it. */
function withoutFinalPeriod(message) {
  return message.endsWith(".") ? message.slice(0, -1) : message;
}

/**
 * Describe one issue in plain text, such as
 * "Term is obsolete (ontology_class_id). Replaced by GO:0005515."
 *
 * Most issues start with their type's title from `titles`, a `Map` of issue type to
 * title. An issue whose type is not in `titles`, such as a structural issue, starts
 * with its own message instead. A duplicate starts by counting and listing the
 * annotations it duplicates.
 *
 * A GO Rule issue, whose type starts with `gorule_`, starts with the rule's ID and
 * the issue's message, such as "GORULE:0000043: This evidence requires
 * with_or_from values". The message says what is wrong with this annotation. One
 * rule can fail in several ways, and its title would only restate the rule. The
 * title still appears in the issue-type filter and in the report's table.
 *
 * The field the issue concerns follows in parentheses, and any details follow last,
 * each as a sentence.
 */
export function issueText(issue, titles) {
  const details = issue.details ?? {};
  let text;
  if (issue.type.startsWith("gorule_")) {
    text = `${goRuleId(issue.type)}: ${withoutFinalPeriod(issue.message)}`;
  } else {
    text = titles.get(issue.type) ?? withoutFinalPeriod(issue.message);
  }
  if (Array.isArray(details.peer_ids)) {
    const peers = details.peer_ids;
    const noun = peers.length === 1 ? "annotation" : "annotations";
    text = `Duplicates ${peers.length} other ${noun}: ${listText(peers)}`;
  }
  const field = fieldName(issue.location);
  if (field !== null) {
    text = `${text} (${field})`;
  }
  const sentences = detailSentences(details);
  if (sentences.length === 0) {
    return text;
  }
  return `${text}. ${sentences.join(" ")}`;
}

/** Show an extension as `relation(term)`, such as "BFO:0000066(CL:0000540)". */
function extensionText(extension) {
  if (extension === null || typeof extension !== "object" || Array.isArray(extension)) {
    return valueText(extension);
  }
  return `${valueText(extension.extension_relation)}(${valueText(extension.extension_term)})`;
}

/** List a value's entries as text, one per value. A value that is not a list has one. */
function listEntries(values, itemText = valueText) {
  if (!Array.isArray(values)) {
    return [valueText(values)];
  }
  return values.map((value) => itemText(value));
}

/** List an optional list's entries, which is empty when the annotation has none. */
function optionalListEntries(values, itemText) {
  if (isMissing(values)) {
    return [];
  }
  return listEntries(values, itemText);
}

/**
 * Show an annotation as the nine cells of a findings table row, or return null when
 * the annotation no longer exists.
 *
 * The cells are Subject, Relation, Term, Evidence, References, With/from,
 * Extensions, Date, and Assigned by. A negated relation starts with "NOT". References,
 * With/from, and Extensions are lists of text, with one entry per value, so that the
 * page can show each on its own line. Each extension reads `relation(term)`. The other
 * cells are text.
 *
 * The annotation is the data as it was checked. A finding with structural issues
 * can hold data that does not follow the Standard Annotation schema, so every cell
 * shows whatever value is there. A missing required value reads `NOT_RECORDED`. A
 * value that is not a list becomes a list of one entry. An annotation without
 * with/from values or extensions has empty lists for them.
 */
export function annotationCells(annotation) {
  if (isMissing(annotation)) {
    return null;
  }
  const relation = valueText(annotation.relation);
  const negated = annotation.negation === true && !isMissing(annotation.relation);
  return [
    valueText(annotation.db_object_id),
    negated ? `NOT ${relation}` : relation,
    valueText(annotation.ontology_class_id),
    valueText(annotation.evidence_type),
    listEntries(annotation.references),
    optionalListEntries(annotation.with_or_from),
    optionalListEntries(annotation.annotation_extensions, extensionText),
    valueText(annotation.annotation_date),
    valueText(annotation.assigned_by),
  ];
}
