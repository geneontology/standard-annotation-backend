import assert from "node:assert/strict";
import test from "node:test";
import {
  afterGrantRejected, apiHeaders, errorMessage, grantLabel, grantStorageKey, initialGrant, navLinks,
  responseOutcome, settleResponses, signInUrl,
} from "../../src/standard_annotation_backend/static/common/session.mjs";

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

test("error envelopes read plainly", () => {
  assert.equal(errorMessage({error: {message: "Permission denied"}}, "x"), "Permission denied");
  assert.equal(errorMessage(null, "Request failed"), "Request failed");
});

test("a 401 for an old sign-in asks to sign in again, any other 401 means signed out, an unavailable grant is rejected, and others are errors", () => {
  const envelope = (code) => ({error: {code, message: "x"}});
  assert.equal(responseOutcome(200, {items: []}), "ok");
  assert.equal(responseOutcome(204, null), "ok");
  assert.equal(responseOutcome(401, envelope("session_required")), "signed-out");
  assert.equal(responseOutcome(401, envelope("authentication_required")), "signed-out");
  assert.equal(responseOutcome(401, null), "signed-out");
  assert.equal(responseOutcome(401, envelope("management_session_required")), "sign-in-again");
  assert.equal(responseOutcome(403, envelope("management_session_required")), "error");
  assert.equal(responseOutcome(403, envelope("grant_not_available")), "grant-rejected");
  assert.equal(responseOutcome(403, envelope("permission_denied")), "error");
  assert.equal(responseOutcome(400, envelope("grant_required")), "error");
  assert.equal(responseOutcome(500, null), "error");
});

test("when reads fail together, signed out wins, then sign in again, then a rejected grant, then the first error", () => {
  const ok = {outcome: "ok", payload: {items: []}};
  const error = (message, code) => ({outcome: "error", payload: {error: {code, message}}});
  const signedOut = {outcome: "signed-out", payload: null};
  const again = {outcome: "sign-in-again", payload: null};
  const rejected = {outcome: "grant-rejected", payload: null};
  assert.deepEqual(settleResponses([error("a", "x"), rejected, again, signedOut], "Failed"),
                   {state: "handed-off", outcome: "signed-out"});
  assert.deepEqual(settleResponses([rejected, again], "Failed"), {state: "handed-off", outcome: "sign-in-again"});
  assert.deepEqual(settleResponses([error("a", "x"), rejected], "Failed"),
                   {state: "handed-off", outcome: "grant-rejected"});
  assert.deepEqual(settleResponses([ok, error("first", "report_not_found"), error("second", "y")], "Failed"),
                   {state: "error", message: "first", code: "report_not_found"});
  assert.deepEqual(settleResponses([{outcome: "error", payload: null}], "Failed"),
                   {state: "error", message: "Failed", code: null});
  assert.deepEqual(settleResponses([ok, ok], "Failed"), {state: "ready", payloads: [{items: []}, {items: []}]});
});

test("a grant rejected once reloads the session, and the same grant rejected again gives up", () => {
  const first = afterGrantRejected([], "g-1");
  assert.deepEqual(first, {action: "reload", rejectedIds: ["g-1"]});
  assert.deepEqual(afterGrantRejected(first.rejectedIds, "g-2"), {action: "reload", rejectedIds: ["g-1", "g-2"]});
  assert.deepEqual(afterGrantRejected(["g-1", "g-2"], "g-1"), {action: "give-up", rejectedIds: ["g-1", "g-2"]});
});

test("the navigation links every page and marks the section the reader is in", () => {
  assert.deepEqual(navLinks("/qc-reports"), [
    {label: "QC reports", href: "/qc-reports", current: "page"},
    {label: "API tokens", href: "/token-management", current: null},
    {label: "API docs", href: "/docs", current: null},
  ]);
  assert.deepEqual(navLinks("/qc-reports/r1/findings").map((link) => link.current), ["true", null, null]);
  assert.deepEqual(navLinks("/token-management").map((link) => link.current), [null, "page", null]);
  assert.deepEqual(navLinks("/qc-reports-old").map((link) => link.current), [null, null, null]);
});

test("the remembered authorization is kept per user, under a key every page shares", () => {
  assert.equal(grantStorageKey("u-1"), "sabe.grant.u-1");
});

test("headers carry a JSON content type only when a body is sent", () => {
  assert.deepEqual(apiHeaders({hasBody: true}),
                   {Accept: "application/json", "Content-Type": "application/json"});
});
