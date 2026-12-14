// Pure helpers for every page's sign-in, grants, requests, and navigation. This
// module imports nothing so that Node can test it. See
// tests/javascript/common_session.test.mjs.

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

/** Name the `localStorage` key that remembers one user's chosen grant, for every page. */
export function grantStorageKey(userId) {
  return `sabe.grant.${userId}`;
}

/** Choose the grant to start with, or null when the user must pick one. */
export function initialGrant(grants, rememberedId) {
  if (grants.length === 1) {
    return grants[0];
  }
  return grants.find((grant) => grant.grant_id === rememberedId) ?? null;
}

/**
 * Build request headers, adding the grant and CSRF value only when given.
 *
 * A JSON content type is added only when `hasBody` is true.
 */
export function apiHeaders({grantId = null, csrfToken = null, hasBody = false} = {}) {
  const headers = {Accept: "application/json"};
  if (hasBody) {
    headers["Content-Type"] = "application/json";
  }
  if (grantId) {
    headers["SABE-Grant"] = grantId;
  }
  if (csrfToken) {
    headers["X-CSRF-Token"] = csrfToken;
  }
  return headers;
}

/**
 * Decide what the page does with a response. The outcomes are these:
 * - "ok" on success;
 * - "sign-in-again" on a 401 that says the sign-in is too old for token management;
 * - "signed-out" on any other 401;
 * - "grant-rejected" when the chosen grant is no longer offered;
 * - "error" otherwise.
 */
export function responseOutcome(status, payload) {
  if (status >= 200 && status < 300) {
    return "ok";
  }
  if (status === 401) {
    return payload?.error?.code === "management_session_required" ? "sign-in-again" : "signed-out";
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

const HAND_OFFS = ["signed-out", "sign-in-again", "grant-rejected"];

/**
 * Combine the responses of reads that a page makes together into one result.
 *
 * Each response is `{outcome, payload}`. Returns one of these:
 * - `{state: "handed-off", outcome}`, when any response needs the page to leave its
 *   normal flow. The outcome is the first of "signed-out", "sign-in-again", and
 *   "grant-rejected" that any response has;
 * - `{state: "error", message, code}`, from the first "error" response, with
 *   `fallbackMessage` when it has no message;
 * - `{state: "ready", payloads}`, with every payload in order.
 */
export function settleResponses(responses, fallbackMessage) {
  const outcomes = responses.map((response) => response.outcome);
  const handedOff = HAND_OFFS.find((outcome) => outcomes.includes(outcome));
  if (handedOff) {
    return {state: "handed-off", outcome: handedOff};
  }
  const failed = responses.find((response) => response.outcome !== "ok");
  if (failed) {
    return {
      state: "error",
      message: errorMessage(failed.payload, fallbackMessage),
      code: failed.payload?.error?.code ?? null,
    };
  }
  return {state: "ready", payloads: responses.map((response) => response.payload)};
}

/**
 * Decide what to do when the API rejects the chosen grant.
 *
 * The first rejection of a grant reloads the session, which may offer different
 * grants. A second rejection of the same grant gives up, so the page cannot reload
 * forever. Returns `{action: "reload" | "give-up", rejectedIds}` and never changes
 * `rejectedIds`.
 */
export function afterGrantRejected(rejectedIds, grantId) {
  if (rejectedIds.includes(grantId)) {
    return {action: "give-up", rejectedIds: [...rejectedIds]};
  }
  return {action: "reload", rejectedIds: [...rejectedIds, grantId]};
}

const NAV_PAGES = [
  {label: "QC reports", href: "/qc-reports"},
  {label: "API tokens", href: "/token-management"},
  {label: "API docs", href: "/docs"},
];

/**
 * List the links every page shows, and mark the one for the section `pathname` is in.
 *
 * `current` is "page" for the exact page, "true" for a page inside its section, and
 * null otherwise.
 */
export function navLinks(pathname) {
  return NAV_PAGES.map(({label, href}) => {
    let current = null;
    if (pathname === href) {
      current = "page";
    } else if (pathname.startsWith(`${href}/`)) {
      current = "true";
    }
    return {label, href, current};
  });
}
