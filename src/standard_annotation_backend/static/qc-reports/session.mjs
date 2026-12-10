// Pure helpers for the QC reports page. This module imports nothing so that Node can
// test it. See tests/javascript/qc_reports_session.test.mjs.

const capitalize = (word) => word[0].toUpperCase() + word.slice(1);

/** Label a grant like the token page labels a context, such as "Read · Group · MGI". */
export function grantLabel(grant) {
  const label = `${capitalize(grant.role)} · ${capitalize(grant.scope)}`;
  return grant.group_id ? `${label} · ${grant.group_id}` : label;
}

/** Name the `localStorage` key that remembers one user's chosen grant. */
export function grantStorageKey(userId) {
  return `sabe.qcReports.grant.${userId}`;
}

/** Choose the grant to start with, or null when the user must pick one. */
export function initialGrant(grants, rememberedId) {
  if (grants.length === 1) {
    return grants[0];
  }
  return grants.find((grant) => grant.grant_id === rememberedId) ?? null;
}

/** Build request headers, adding the grant and CSRF value only when given. */
export function apiHeaders({grantId = null, csrfToken = null} = {}) {
  const headers = {Accept: "application/json"};
  if (grantId) {
    headers["SABE-Grant"] = grantId;
  }
  if (csrfToken) {
    headers["X-CSRF-Token"] = csrfToken;
  }
  return headers;
}

/**
 * Decide what the page does with a response: "ok" on success, "signed-out" on any
 * 401, "grant-rejected" when the chosen grant is no longer offered, and otherwise
 * "error".
 */
export function responseOutcome(status, payload) {
  if (status >= 200 && status < 300) {
    return "ok";
  }
  if (status === 401) {
    return "signed-out";
  }
  if (payload?.error?.code === "grant_not_available") {
    return "grant-rejected";
  }
  return "error";
}

/** Read the message from an error envelope, or return `fallback`. */
export function errorMessage(payload, fallback) {
  return payload?.error?.message ?? fallback;
}

/** Describe which groups a report covers. */
export function reportScope(report) {
  return report.owning_group_id ?? "All groups";
}
