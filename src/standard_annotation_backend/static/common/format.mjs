// Pure helpers that build display text shared by every page. This module imports
// nothing so that Node can test it. See tests/javascript/common_format.test.mjs.

/** The text these pages show for a value that a record lacks. */
export const NOT_RECORDED = "Not recorded";

/**
 * Show a time from the API to the minute in UTC, such as "2026-12-08 00:43 UTC".
 *
 * Every reader sees the same text, whatever their own time zone. A missing value,
 * null or undefined, reads `NOT_RECORDED`. Any other value that is not a time is
 * returned unchanged, so the page still shows what the API sent.
 */
export function formatTime(value) {
  if (value === null || value === undefined) {
    return NOT_RECORDED;
  }
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) {
    return value;
  }
  const iso = time.toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}
