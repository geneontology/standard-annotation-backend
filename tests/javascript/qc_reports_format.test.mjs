import assert from "node:assert/strict";
import test from "node:test";
import {
  annotationCells,
  countsScopeNote,
  fieldName,
  filtersPhrase,
  findingsApiPath,
  findingsAvailabilityText,
  findingsErrorText,
  findingsFilters,
  findingsLink,
  findingsNote,
  findingsPaging,
  findingsTotal,
  findingsUrl,
  formatCount,
  goRuleId,
  groupChoices,
  isReportId,
  issueText,
  issueTypeChoices,
  issueTypeRows,
  noReportSentence,
  percentWithIssues,
  reportErrorText,
  reportIdFromPath,
  reportListUrl,
  reportScope,
  reportSentence,
  reportUrl,
  withQuery,
} from "../../src/standard_annotation_backend/static/qc-reports/format.mjs";

test("page URLs carry only the parameters that are set", () => {
  assert.equal(reportListUrl(), "/qc-reports");
  assert.equal(reportListUrl("abc"), "/qc-reports?cursor=abc");
  assert.equal(reportUrl("r1"), "/qc-reports/r1");
  assert.equal(findingsUrl("r1"), "/qc-reports/r1/findings");
  assert.equal(
    findingsUrl("r1", {
      issueType: "unknown_entity",
      group: "http://zfin.org",
      cursor: "c",
      page: 2,
    }),
    "/qc-reports/r1/findings?issue_type=unknown_entity&group=http%3A%2F%2Fzfin.org&cursor=c&page=2",
  );
});

test("a report page reads its report ID from its own path", () => {
  assert.equal(reportIdFromPath("/qc-reports/r1"), "r1");
  assert.equal(reportIdFromPath("/qc-reports/r1/findings"), "r1");
  assert.equal(reportIdFromPath("/qc-reports/a%20b"), "a b");
  assert.equal(reportIdFromPath("/qc-reports/%E0%A4%A"), "%E0%A4%A");
});

test("API paths leave out parameters that are missing or empty", () => {
  assert.equal(withQuery("/reports/annotation-qc", {cursor: null}), "/reports/annotation-qc");
  assert.equal(withQuery("/reports/annotation-qc", {cursor: ""}), "/reports/annotation-qc");
  assert.equal(withQuery("/reports/annotation-qc", {cursor: "a+b"}), "/reports/annotation-qc?cursor=a%2Bb");
});

test("findings availability reads as plain words", () => {
  assert.equal(findingsAvailabilityText(true), "Available");
  assert.equal(findingsAvailabilityText(false), "No longer kept");
});

test("a report's scope names its group, or all groups", () => {
  assert.equal(reportScope({owning_group_id: null}), "All groups");
  assert.equal(reportScope({owning_group_id: "MGI"}), "MGI");
});

test("share with issues is a whole percent and never divides by zero", () => {
  assert.equal(percentWithIssues(38297, 33919), "89%");
  assert.equal(percentWithIssues(0, 0), "0%");
  assert.equal(percentWithIssues(165476, 1), "less than 1%");
});

test("share with issues reads 100% only when every checked annotation has issues", () => {
  assert.equal(percentWithIssues(38297, 38297), "100%");
  assert.equal(percentWithIssues(38297, 38290), "more than 99%");
  assert.equal(percentWithIssues(200, 199), "more than 99%");
  assert.equal(percentWithIssues(1000, 994), "99%");
});

test("counts are shown with grouped digits", () => {
  assert.equal(formatCount(204681), "204,681");
  assert.equal(formatCount(0), "0");
});

test("the report sentence states scope and status in plain words", () => {
  const t = () => "2026-12-08 00:43 UTC";
  const base = {
    owning_group_id: null,
    requested_by: "scheduler",
    completed_at: "x",
    error: null
  };
  assert.equal(reportSentence({...base, status: "succeeded"}, t),
    "This report checked all groups. It succeeded at 2026-12-08 00:43 UTC, at the request of scheduler.");
  assert.equal(reportSentence({
      ...base,
      owning_group_id: "http://zfin.org",
      status: "running"
    }, t),
    "This report checked http://zfin.org. It is still running, so its counts are not final.");
  assert.equal(reportSentence({...base, status: "queued"}, t),
    "This report checked all groups. It is still running, so its counts are not final.");
  assert.equal(reportSentence({
      ...base,
      status: "failed",
      error: "reference_data_unavailable"
    }, t),
    "This report checked all groups. It failed with the error reference_data_unavailable.");
});

test("a reader whose grant covers less than the report is told what its counts cover", () => {
  const allGroups = {owning_group_id: null};
  const zfinReport = {owning_group_id: "http://zfin.org"};
  const groupGrant = {scope: "group", group_id: "http://zfin.org"};
  const selfGrant = {scope: "self", group_id: "http://zfin.org"};
  const globalGrant = {scope: "global", group_id: null};
  const selfNote = "These counts cover the whole group. Findings show only annotations you created.";
  assert.equal(countsScopeNote(groupGrant, allGroups), "These counts cover only http://zfin.org.");
  assert.equal(countsScopeNote(groupGrant, zfinReport), null);
  assert.equal(countsScopeNote(selfGrant, allGroups), selfNote);
  assert.equal(countsScopeNote(selfGrant, zfinReport), selfNote);
  assert.equal(countsScopeNote(globalGrant, allGroups), null);
  assert.equal(countsScopeNote(globalGrant, zfinReport), null);
});

test("counts link to findings only when findings are kept and the count is not zero", () => {
  const kept = {report_id: "r1", findings_available: true};
  assert.equal(findingsLink(kept, 3, {issueType: "unknown_entity"}),
    "/qc-reports/r1/findings?issue_type=unknown_entity");
  assert.equal(findingsLink(kept, 3, {
      issueType: "unknown_entity",
      group: "http://zfin.org"
    }),
    "/qc-reports/r1/findings?issue_type=unknown_entity&group=http%3A%2F%2Fzfin.org");
  assert.equal(findingsLink(kept, 0, {issueType: "unknown_entity"}), null);
  assert.equal(findingsLink({...kept, findings_available: false}, 3, {}), null);
});

test("only a succeeded report whose findings were replaced explains why its counts have no links", () => {
  assert.equal(findingsNote({status: "succeeded", findings_available: true}), null);
  assert.equal(findingsNote({status: "succeeded", findings_available: false}),
    "This report's findings are no longer kept, because only the latest report of each scope keeps its findings.");
  assert.equal(findingsNote({status: "running", findings_available: false}), null);
  assert.equal(findingsNote({status: "failed", findings_available: false}), null);
});

test("issue types are listed in issue-type list order, and unlisted types by name", () => {
  const issueTypes = [
    {issue_type: "structural", title: "Annotation fails the schema", link: null},
    {
      issue_type: "unknown_entity",
      title: "Subject is not an active entity",
      link: null
    },
    {
      issue_type: "gorule_0000016",
      title: "IC annotations require a With/From GO ID",
      link: "https://go/16"
    },
  ];
  const counts = {gorule_0000016: 4, unknown_entity: 35167, retired_type: 2};
  assert.deepEqual(issueTypeRows(counts, issueTypes), [
    {
      issueType: "unknown_entity",
      title: "Subject is not an active entity",
      link: null,
      listed: true
    },
    {
      issueType: "gorule_0000016",
      title: "IC annotations require a With/From GO ID",
      link: "https://go/16",
      listed: true
    },
    {issueType: "retired_type", title: "retired_type", link: null, listed: false},
  ]);
});

test("each row says whether the issue-type list names its type, since only those types have findings to read", () => {
  const issueTypes = [{
    issue_type: "unknown_entity",
    title: "Subject is not an active entity",
    link: null
  }];
  const rows = issueTypeRows({retired_type: 2, unknown_entity: 3}, issueTypes);
  assert.deepEqual(rows.map((row) => [row.issueType, row.listed]), [["unknown_entity", true], ["retired_type", false]]);
});

test("an issue type gets a row only when the report counted it, whatever its name", () => {
  const issueTypes = [{
    issue_type: "constructor",
    title: "Named like an object property",
    link: null
  }];
  assert.deepEqual(issueTypeRows({}, issueTypes), []);
});

test("a GO Rule is named by its go-site identifier", () => {
  assert.equal(goRuleId("gorule_0000016"), "GORULE:0000016");
});

test("only a UUID-shaped report ID is read from the API", () => {
  assert.equal(isReportId("1b2a2c7e-0000-0000-0000-000000000000"), true);
  assert.equal(isReportId("1B2A2C7E-ABCD-0000-0000-00000000000F"), true);
  assert.equal(isReportId("issue-types"), false);
  assert.equal(isReportId("not-a-uuid"), false);
  assert.equal(isReportId(""), false);
  assert.equal(isReportId("1b2a2c7e-0000-0000-0000-000000000000/findings"), false);
  assert.equal(noReportSentence("issue-types"), "No report has the ID issue-types.");
});

test("a findings page reads its filters and page from its query string", () => {
  assert.deepEqual(
    findingsFilters("?issue_type=unknown_entity&group=http%3A%2F%2Fzfin.org&cursor=c&page=3"),
    {issueType: "unknown_entity", group: "http://zfin.org", cursor: "c", page: 3},
  );
  assert.deepEqual(findingsFilters("?issue_type=&group="), {
    issueType: null,
    group: null,
    cursor: null,
    page: 1,
  });
  assert.deepEqual(findingsFilters(""), {issueType: null, group: null, cursor: null, page: 1});
});

test("a findings page without a cursor is the first page, whatever page number its URL claims", () => {
  assert.equal(findingsFilters("?page=3").page, 1);
});

test("a findings page with a cursor but no usable page number doesn't know its page", () => {
  assert.equal(findingsFilters("?cursor=c").page, null);
  assert.equal(findingsFilters("?cursor=c&page=0").page, null);
  assert.equal(findingsFilters("?cursor=c&page=2.5").page, null);
  assert.equal(findingsFilters("?cursor=c&page=two").page, null);
});

test("a findings page says which page it is of how many, and links to the first and next pages", () => {
  const filters = {issueType: "unknown_entity", group: "http://zfin.org", cursor: "c", page: 2};
  assert.deepEqual(findingsPaging("r1", filters, {total: 120, limit: 50, next_cursor: "d"}), {
    position: "Page 2 of 3",
    firstUrl: "/qc-reports/r1/findings?issue_type=unknown_entity&group=http%3A%2F%2Fzfin.org",
    nextUrl: "/qc-reports/r1/findings?issue_type=unknown_entity&group=http%3A%2F%2Fzfin.org"
      + "&cursor=d&page=3",
  });
});

test("the first findings page has no first-page link, and the last has no next-page link", () => {
  const first = {issueType: null, group: null, cursor: null, page: 1};
  assert.deepEqual(findingsPaging("r1", first, {total: 100, limit: 50, next_cursor: "d"}), {
    position: "Page 1 of 2",
    firstUrl: null,
    nextUrl: "/qc-reports/r1/findings?cursor=d&page=2",
  });
  const last = {issueType: null, group: null, cursor: "d", page: 2};
  assert.deepEqual(findingsPaging("r1", last, {total: 100, limit: 50, next_cursor: null}), {
    position: "Page 2 of 2",
    firstUrl: "/qc-reports/r1/findings",
    nextUrl: null,
  });
});

test("findings that fit on one page need no paging", () => {
  const filters = {issueType: null, group: null, cursor: null, page: 1};
  assert.equal(findingsPaging("r1", filters, {total: 4, limit: 50, next_cursor: null}), null);
});

test("a findings page that doesn't know its number gives only the page count, and so does its next page", () => {
  const unknown = {issueType: null, group: null, cursor: "c", page: null};
  const pastTheLast = {...unknown, page: 9};
  for (const filters of [unknown, pastTheLast]) {
    assert.deepEqual(findingsPaging("r1", filters, {total: 120, limit: 50, next_cursor: "d"}), {
      position: "3 pages",
      firstUrl: "/qc-reports/r1/findings",
      nextUrl: "/qc-reports/r1/findings?cursor=d",
    });
  }
});

test("the findings page asks the API for annotations and a total, and sends the group as owning_group_id", () => {
  assert.equal(findingsApiPath("r1", {issueType: null, group: null, cursor: null}),
    "/reports/annotation-qc/r1/findings?include_annotation=true&include_total=true");
  assert.equal(
    findingsApiPath("r1", {
      issueType: "unknown_entity",
      group: "http://zfin.org",
      cursor: "a+b"
    }),
    "/reports/annotation-qc/r1/findings?include_annotation=true&include_total=true"
    + "&issue_type=unknown_entity&owning_group_id=http%3A%2F%2Fzfin.org&cursor=a%2Bb",
  );
});

test("the findings page names its filters in plain words", () => {
  assert.equal(filtersPhrase(null, null), "for all issue types and all groups");
  assert.equal(filtersPhrase("Term is obsolete", null), 'for the issue type "Term is obsolete" and all groups');
  assert.equal(filtersPhrase(null, "http://zfin.org"), "for all issue types and the group http://zfin.org");
  assert.equal(filtersPhrase("Term is obsolete", "http://zfin.org"),
    'for the issue type "Term is obsolete" and the group http://zfin.org');
});

test("filters offer the issue types the report counted, and the report's groups", () => {
  const issueTypes = [
    {issue_type: "structural", title: "Annotation fails the schema", link: null},
    {
      issue_type: "unknown_entity",
      title: "Subject is not an active entity",
      link: null
    },
    {issue_type: "obsolete_term", title: "Term is obsolete", link: null},
  ];
  const counts = {unknown_entity: 3, structural: 1};
  assert.deepEqual(issueTypeChoices(issueTypes, counts, null).map((choice) => choice.issueType),
    ["structural", "unknown_entity"]);
  assert.deepEqual(issueTypeChoices(issueTypes, counts, "obsolete_term"), [
    {
      issueType: "structural",
      title: "Annotation fails the schema",
      link: null,
      listed: true
    },
    {
      issueType: "unknown_entity",
      title: "Subject is not an active entity",
      link: null,
      listed: true
    },
    {issueType: "obsolete_term", title: "Term is obsolete", link: null, listed: true},
  ]);
  const byGroup = {"http://mgi.org": {}, "http://zfin.org": {}};
  assert.deepEqual(groupChoices(byGroup, null), ["http://mgi.org", "http://zfin.org"]);
  assert.deepEqual(groupChoices(byGroup, "http://zfin.org"), ["http://mgi.org", "http://zfin.org"]);
  assert.deepEqual(groupChoices(byGroup, "http://other.org"),
    ["http://mgi.org", "http://zfin.org", "http://other.org"]);
});

test("a findings page that cannot list findings says why", () => {
  assert.equal(findingsErrorText("report_findings_expired"),
    "This report's findings are no longer kept, because only the latest report of each scope keeps its findings.");
  assert.equal(findingsErrorText("report_not_completed"),
    "This report has not succeeded, so it has no findings to show.");
  assert.equal(findingsErrorText("report_not_found"), null);
  assert.equal(findingsErrorText(null), null);
});

test("a report the API can't find reads like a malformed report ID; other errors keep the API's message", () => {
  const reportId = "1b2a2c7e-0000-0000-0000-000000000000";
  assert.equal(reportErrorText({
      code: "report_not_found",
      message: "Report was not found"
    }, reportId),
    "No report has the ID 1b2a2c7e-0000-0000-0000-000000000000.");
  assert.equal(reportErrorText({
      code: "request_validation_error",
      message: "Request validation failed"
    }, reportId),
    "Request validation failed");
  assert.equal(reportErrorText({
    code: null,
    message: "The request failed."
  }, reportId), "The request failed.");
});

const titles = new Map([
  ["unknown_entity", "Subject is not an active entity"],
  ["obsolete_term", "Term is obsolete"],
  ["duplicate_annotation", "Annotation duplicates other annotations"],
  ["gorule_0000027", "Identifiers and assigned_by must match go-site metadata"],
  ["gorule_0000030", "Only valid GO_REFs are allowed"],
  ["gorule_0000043", "Evidence, references, and with/from must follow evidence usage constraints"],
  ["gorule_0000061", "Relation must be allowed for the term's branch"],
  ["gorule_0000018", "IPI annotations require a With/From entry"],
  ["alternate_term_id", "Identifier is an alternative ID"],
]);

test("issue text names the problem, the field, and the details in plain words", () => {
  assert.equal(issueText({
      type: "unknown_entity",
      location: ["annotation", "db_object_id"],
      message: "m"
    }, titles),
    "Subject is not an active entity (db_object_id)");
  assert.equal(issueText({
      type: "obsolete_term", location: ["annotation", "ontology_class_id"], message: "m",
      details: {replaced_by: ["GO:1"], consider: ["GO:2", "GO:3"]}
    }, titles),
    "Term is obsolete (ontology_class_id). Replaced by GO:1. Consider GO:2, GO:3.");
  assert.equal(issueText({
      type: "duplicate_annotation", location: ["annotation"], message: "m",
      details: {peer_ids: ["a", "b"]}
    }, titles),
    "Duplicates 2 other annotations: a, b");
  assert.equal(issueText({
      type: "gorule_0000061", location: ["annotation", "relation"],
      message: "Relation is not allowed for the term's branch",
      details: {allowed_relations: ["RO:1", "RO:2"]}
    }, titles),
    "GORULE:0000061: Relation is not allowed for the term's branch (relation). Allowed relations are RO:1, RO:2.");
});

test("a GO Rule issue reads as the rule's ID and its message, so each way a rule fails reads differently", () => {
  assert.equal(issueText({
      type: "gorule_0000027", location: ["annotation", "db_object_id"],
      message: "Prefix is not a database in db-xrefs.yaml"
    }, titles),
    "GORULE:0000027: Prefix is not a database in db-xrefs.yaml (db_object_id)");
  assert.equal(issueText({
      type: "gorule_0000027", location: ["annotation", "assigned_by"],
      message: "assigned_by is not a group shorthand in groups.yaml"
    }, titles),
    "GORULE:0000027: assigned_by is not a group shorthand in groups.yaml (assigned_by)");
  assert.equal(issueText({
      type: "gorule_0000043", location: ["annotation"],
      message: "This evidence requires with_or_from values"
    }, titles),
    "GORULE:0000043: This evidence requires with_or_from values");
  assert.equal(issueText({
      type: "gorule_0000030", location: ["annotation", "references", 1],
      message: "GO_REF reference is an alternative ID",
      details: {primary_id: "GO_REF:0000002"}
    }, titles),
    "GORULE:0000030: GO_REF reference is an alternative ID (references). Primary ID GO_REF:0000002.");
});

test("a GO Rule issue does not repeat the rule's title", () => {
  assert.equal(issueText({
      type: "gorule_0000018", location: ["annotation", "with_or_from"],
      message: "IPI evidence requires with_or_from values"
    }, titles),
    "GORULE:0000018: IPI evidence requires with_or_from values (with_or_from)");
});

test("a message's own final period is dropped so the field can follow it", () => {
  assert.equal(issueText({
      type: "gorule_0000043", location: ["annotation"],
      message: "This evidence cannot have with_or_from values."
    }, titles),
    "GORULE:0000043: This evidence cannot have with_or_from values");
  assert.equal(issueText({
      type: "gorule_0000018", location: ["annotation", "with_or_from"],
      message: "IPI evidence requires with_or_from values."
    }, titles),
    "GORULE:0000018: IPI evidence requires with_or_from values (with_or_from)");
});

test("a GO Rule the issue-type list doesn't name still reads as its ID and message", () => {
  assert.equal(issueText({
      type: "gorule_0000099", location: ["annotation", "relation"],
      message: "Relation is not allowed"
    }, titles),
    "GORULE:0000099: Relation is not allowed (relation)");
});

test("issues of unlisted types show their message, and list indexes are skipped", () => {
  assert.equal(issueText({
      type: "missing",
      location: ["annotation", "references"],
      message: "Field required"
    }, titles),
    "Field required (references)");
  assert.equal(fieldName(["annotation", "with_or_from", 0]), "with_or_from");
  assert.equal(fieldName(["annotation"]), null);
});

test("annotation cells read as plain text with one entry per list value, and a missing annotation has none", () => {
  assert.equal(annotationCells(null), null);
  assert.deepEqual(annotationCells({
    db_object_id: "ZFIN:ZDB-GENE-1",
    negation: true,
    relation: "RO:0002327",
    ontology_class_id: "GO:0005515",
    evidence_type: "ECO:0000314",
    references: ["PMID:1", "DOI:2"],
    with_or_from: [],
    annotation_extensions: [{
      extension_relation: "BFO:0000066",
      extension_term: "CL:0000540"
    }],
    annotation_date: "2026-04-16",
    assigned_by: "ZFIN",
  }), ["ZFIN:ZDB-GENE-1", "NOT RO:0002327", "GO:0005515", "ECO:0000314", ["PMID:1", "DOI:2"], [],
    ["BFO:0000066(CL:0000540)"], "2026-04-16", "ZFIN"]);
});

test("details name a primary ID, and details of an unlisted shape show their keys and values", () => {
  assert.equal(issueText({
      type: "alternate_term_id",
      location: ["annotation", "ontology_class_id"],
      message: "m",
      details: {primary_id: "GO:0005515"}
    }, titles),
    "Identifier is an alternative ID (ontology_class_id). Primary ID GO:0005515.");
  assert.equal(issueText({
      type: "obsolete_term", location: ["annotation", "ontology_class_id"], message: "m",
      details: {suggested: ["GO:4", "GO:5"], source: "go"}
    }, titles),
    "Term is obsolete (ontology_class_id). suggested: GO:4, GO:5; source: go.");
});

test("issue details read the same whatever order their keys arrive in", () => {
  assert.equal(issueText({
      type: "obsolete_term", location: ["annotation", "ontology_class_id"], message: "m",
      details: {consider: ["GO:2"], replaced_by: ["GO:1"]}
    }, titles),
    "Term is obsolete (ontology_class_id). Replaced by GO:1. Consider GO:2.");
  assert.equal(issueText({
      type: "obsolete_term", location: ["annotation", "ontology_class_id"], message: "m",
      details: {replaced_by: [], consider: []}
    }, titles),
    "Term is obsolete (ontology_class_id)");
});

test("one duplicate peer is named in the singular, and an empty relation list says none are allowed", () => {
  assert.equal(issueText({
      type: "duplicate_annotation", location: ["annotation"], message: "m",
      details: {peer_ids: ["a"]}
    }, titles),
    "Duplicates 1 other annotation: a");
  assert.equal(issueText({
      type: "gorule_0000061", location: ["annotation", "relation"],
      message: "Relation is not allowed for the term's branch",
      details: {allowed_relations: []}
    }, titles),
    "GORULE:0000061: Relation is not allowed for the term's branch (relation). No relations are allowed.");
  assert.equal(fieldName(["annotation", "annotation_extensions", 0, "extension_term"]), "extension_term");
});

test("annotation data that fails the schema still reads as text", () => {
  assert.deepEqual(annotationCells({
    relation: "RO:0002327",
    references: "PMID:1",
    with_or_from: null,
    annotation_extensions: [{extension_term: "CL:1"}],
    annotation_date: 20260416,
  }), ["Not recorded", "RO:0002327", "Not recorded", "Not recorded", ["PMID:1"], [],
    ["Not recorded(CL:1)"], "20260416", "Not recorded"]);
  assert.deepEqual(annotationCells({
    references: [],
    negation: true
  })?.slice(0, 2), ["Not recorded", "Not recorded"]);
});

test("filters offer issue types the issue-type list doesn't name, titled by their name", () => {
  const issueTypes = [
    {
      issue_type: "unknown_entity",
      title: "Subject is not an active entity",
      link: null
    },
  ];
  const counts = {unknown_entity: 3, retired_type: 2};
  assert.deepEqual(issueTypeChoices(issueTypes, counts, null), [
    {
      issueType: "unknown_entity",
      title: "Subject is not an active entity",
      link: null,
      listed: true
    },
    {issueType: "retired_type", title: "retired_type", link: null, listed: false},
  ]);
  assert.deepEqual(issueTypeChoices(issueTypes, counts, "retired_type").map((choice) => choice.issueType),
    ["unknown_entity", "retired_type"]);
  assert.deepEqual(issueTypeChoices(issueTypes, {unknown_entity: 3}, "older_type"), [
    {
      issueType: "unknown_entity",
      title: "Subject is not an active entity",
      link: null,
      listed: true
    },
    {issueType: "older_type", title: "older_type", link: null, listed: false},
  ]);
});

test("the findings total counts matching annotations in plain words, and is left out when there are none", () => {
  assert.deepEqual(findingsTotal(44603), {count: "44,603", words: "annotations with issues"});
  assert.deepEqual(findingsTotal(1), {count: "1", words: "annotation with issues"});
  assert.equal(findingsTotal(0), null);
  assert.equal(findingsTotal(null), null);
});
