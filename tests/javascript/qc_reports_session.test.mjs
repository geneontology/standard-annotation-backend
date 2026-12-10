import assert from "node:assert/strict";
import test from "node:test";
import {
  apiHeaders, errorMessage, grantLabel, initialGrant, reportScope, responseOutcome,
} from "../../src/standard_annotation_backend/static/qc-reports/session.mjs";

const mgi = {grant_id: "g-1", role: "read", scope: "group", group_id: "MGI"};
const all = {grant_id: "g-2", role: "admin", scope: "global", group_id: null};

test("grants are labeled like token contexts", () => {
  assert.equal(grantLabel(mgi), "Read · Group · MGI");
  assert.equal(grantLabel(all), "Admin · Global");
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
