// Pure rules for the API tokens page. This module imports nothing so that Node can
// test it. See tests/javascript/token_management.test.mjs.

const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

const CUSTOM_EXPIRATION_REFUSED =
  "Choose a custom expiration after now and no more than one year away.";

/**
 * Add calendar months to a time in UTC. A day of the month that the new month lacks
 * becomes that month's last day, so January 31 plus one month is February 28 or 29.
 */
function addUtcCalendarMonths(date, months) {
  const result = new Date(date);
  const day = result.getUTCDate();
  result.setUTCDate(1);
  result.setUTCMonth(result.getUTCMonth() + months);
  const lastDay = new Date(
    Date.UTC(result.getUTCFullYear(), result.getUTCMonth() + 1, 0),
  ).getUTCDate();
  result.setUTCDate(Math.min(day, lastDay));
  return result;
}

/**
 * Return the time a new token expires, as an ISO 8601 string in UTC.
 *
 * `choice` is "week", "month", "year", or "custom". A month and a year are counted in
 * calendar months in UTC from `now`. For "custom", `customValue` is a time that `Date`
 * can read. A date and time without a zone, which a `datetime-local` field gives, is
 * read in the reader's own time zone.
 *
 * Throws an `Error`, whose message the page shows, when the custom value is empty,
 * cannot be read, is not after `now`, or is more than one year after `now`. The API
 * refuses such times too, so the page catches them before sending anything.
 */
export function expirationForChoice(choice, now, customValue = "") {
  if (choice === "week") {
    return new Date(now.getTime() + WEEK_MS).toISOString();
  }
  if (choice === "month") {
    return addUtcCalendarMonths(now, 1).toISOString();
  }
  if (choice === "year") {
    return addUtcCalendarMonths(now, 12).toISOString();
  }

  const custom = new Date(customValue);
  const latest = addUtcCalendarMonths(now, 12);
  if (!customValue || Number.isNaN(custom.getTime()) || custom <= now || custom > latest) {
    throw new Error(CUSTOM_EXPIRATION_REFUSED);
  }
  return custom.toISOString();
}

/**
 * Describe whether a token still works, for the history table.
 *
 * Returns "Revoked", "Expired", "Authorization removed", or "Active". When more than
 * one applies, the first in that order wins. For example, a revoked token that has
 * also expired reads "Revoked".
 */
export function tokenStatus(token, now = new Date()) {
  if (token.revoked_at) {
    return "Revoked";
  }
  if (new Date(token.expires_at) <= now) {
    return "Expired";
  }
  if (!token.assignment_is_active) {
    return "Authorization removed";
  }
  return "Active";
}
