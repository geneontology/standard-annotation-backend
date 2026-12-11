import assert from "node:assert/strict";
import test from "node:test";
import {
  apiHeaders, errorMessage, grantLabel, initialGrant, reportScope, responseOutcome, signInUrl,
} from "../../src/standard_annotation_backend/static/qc-reports/session.mjs";

const mgi = {grant_id: "g-1", role: "read", scope: "group", group_id: "MGI"};
const all = {grant_id: "g-2", role: "admin", scope: "global", group_id: null};

test("grants are labeled in plain words", () => {
  assert.equal(grantLabel({role: "admin", scope: "global", group_id: null}), "Admin access to all groups");
  assert.equal(grantLabel({role: "read", scope: "group", group_id: "http://zfin.org"}),
               "Read access to http://zfin.org");
  assert.equal(grantLabel({role: "edit", scope: "self", group_id: "http://zfin.org"}),
               "Edit access to your own annotations in http://zfin.org");
});

test("signing in returns to the same page, with its query", () => {
  assert.equal(signInUrl("/qc-reports"), "/auth/github/login?next=%2Fqc-reports");
  assert.equal(
    signInUrl("/qc-reports/r1/findings?issue_type=unknown_entity&group=http://zfin.org"),
    "/auth/github/login?next=%2Fqc-reports%2Fr1%2Ffindings%3Fissue_type%3Dunknown_entity"
      + "%26group%3Dhttp%3A%2F%2Fzfin.org",
  );
});

test("one grant is chosen without memory; otherwise only a remembered, offered grant", () => {
  assert.equal(initialGrant([mgi], null), mgi);
  assert.equal(initialGrant([mgi, all], "g-2"), all);
  assert.equal(initialGrant([mgi, all], null), null);
  assert.equal(initialGrant([mgi, all], "someone-elses-grant"), null);
  assert.equal(initialGrant([], "g-1"), null);
});

test("headers carry the grant and CSRF value only when given", () => {
  assert.deepEqual(apiHeaders(), {Accept: "application/json"});
  assert.deepEqual(apiHeaders({grantId: "g-1", csrfToken: "sabe_csrf_x"}), {
    Accept: "application/json", "SABE-Grant": "g-1", "X-CSRF-Token": "sabe_csrf_x",
  });
});

test("error envelopes and scopes read plainly", () => {
  assert.equal(errorMessage({error: {message: "Permission denied"}}, "x"), "Permission denied");
  assert.equal(errorMessage(null, "Request failed"), "Request failed");
  assert.equal(reportScope({owning_group_id: null}), "All groups");
  assert.equal(reportScope({owning_group_id: "MGI"}), "MGI");
});

test("any 401 means signed out; an unavailable grant is rejected; others are errors", () => {
  const envelope = (code) => ({error: {code, message: "x"}});
  assert.equal(responseOutcome(200, {items: []}), "ok");
  assert.equal(responseOutcome(204, null), "ok");
  assert.equal(responseOutcome(401, envelope("session_required")), "signed-out");
  assert.equal(responseOutcome(401, envelope("authentication_required")), "signed-out");
  assert.equal(responseOutcome(401, null), "signed-out");
  assert.equal(responseOutcome(403, envelope("grant_not_available")), "grant-rejected");
  assert.equal(responseOutcome(403, envelope("permission_denied")), "error");
  assert.equal(responseOutcome(400, envelope("grant_required")), "error");
  assert.equal(responseOutcome(500, null), "error");
});
