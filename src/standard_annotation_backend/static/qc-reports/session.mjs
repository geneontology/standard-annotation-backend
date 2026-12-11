// Pure helpers for the QC report pages' sign-in, grants, and requests. This module
// imports nothing so that Node can test it. See
// tests/javascript/qc_reports_session.test.mjs.

const capitalize = (word) => word[0].toUpperCase() + word.slice(1);

/**
 * Describe a grant in plain words, such as "Read access to http://zfin.org".
 *
 * A global grant covers all groups. A self grant covers only the annotations its
 * holder created in its group.
 */
export function grantLabel(grant) {
  const role = capitalize(grant.role);
  if (grant.scope === "global") {
    return `${role} access to all groups`;
  }
  if (grant.scope === "self") {
    return `${role} access to your own annotations in ${grant.group_id}`;
  }
  return `${role} access to ${grant.group_id}`;
}

/** Link to GitHub sign-in, which returns to `pathAndQuery` on SABE afterwards. */
export function signInUrl(pathAndQuery) {
  return `/auth/github/login?next=${encodeURIComponent(pathAndQuery)}`;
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
