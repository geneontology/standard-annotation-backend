import assert from "node:assert/strict";
import test from "node:test";
import {formatTime} from "../../src/standard_annotation_backend/static/common/format.mjs";

test("times are shown to the minute in UTC, and say so", () => {
  assert.equal(formatTime("2026-12-08T00:43:12.345678Z"), "2026-12-08 00:43 UTC");
  assert.equal(formatTime("2026-12-07T17:43:59-07:00"), "2026-12-08 00:43 UTC");
});

test("a time that cannot be read is shown as the API sent it", () => {
  assert.equal(formatTime("not a time"), "not a time");
});

test("a missing time reads as not recorded, never as the start of 1970", () => {
  assert.equal(formatTime(null), "Not recorded");
  assert.equal(formatTime(undefined), "Not recorded");
});
