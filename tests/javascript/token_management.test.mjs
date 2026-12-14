import assert from "node:assert/strict";
import test from "node:test";
import {
  expirationForChoice,
  tokenStatus,
} from "../../src/standard_annotation_backend/static/token-management/tokens.mjs";

test("preset expirations produce UTC timestamps within backend bounds", () => {
  const dstBoundary = new Date("2026-03-10T19:00:00.000Z");
  assert.equal(
    expirationForChoice("week", dstBoundary),
    "2026-03-17T19:00:00.000Z",
  );
  assert.equal(
    expirationForChoice("month", new Date("2027-01-31T20:00:00.000Z")),
    "2027-02-28T20:00:00.000Z",
  );
  assert.equal(
    expirationForChoice("year", dstBoundary),
    "2027-03-10T19:00:00.000Z",
  );
});

test("custom expiration becomes an aware UTC timestamp and enforces one year", () => {
  const now = new Date("2026-09-16T00:00:00.000Z");
  assert.equal(
    expirationForChoice(
      "custom",
      now,
      "2026-10-01T00:00:00-07:00",
    ),
    "2026-10-01T07:00:00.000Z",
  );
  assert.throws(
    () =>
      expirationForChoice(
        "custom",
        now,
        "2027-09-16T00:00:00.001Z",
      ),
    /no more than one year/,
  );
});

test("a custom expiration that is empty, unreadable, or not in the future is refused", () => {
  const now = new Date("2026-09-16T00:00:00.000Z");
  for (const value of ["", "not a date", "2026-09-15T23:59:59Z", "2026-09-16T00:00:00Z"]) {
    assert.throws(() => expirationForChoice("custom", now, value), /after now/, value);
  }
});

test("a token's status puts revoked before expired before a removed authorization", () => {
  const now = new Date("2026-10-01T00:00:00Z");
  const token = {revoked_at: null, expires_at: "2026-10-21T18:00:00Z", assignment_is_active: true};
  assert.equal(tokenStatus(token, now), "Active");
  assert.equal(tokenStatus({...token, assignment_is_active: false}, now), "Authorization removed");
  assert.equal(tokenStatus({...token, expires_at: "2026-09-01T00:00:00Z", assignment_is_active: false}, now),
               "Expired");
  assert.equal(tokenStatus({...token, revoked_at: "2026-09-02T00:00:00Z", expires_at: "2026-09-01T00:00:00Z"}, now),
               "Revoked");
});
