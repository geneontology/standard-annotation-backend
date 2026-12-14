// The one way pages call the API as the signed-in browser. This module imports only
// another pure module so that Node can test it. See
// tests/javascript/common_request.test.mjs.

import {apiHeaders, responseOutcome} from "./session.mjs";

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/**
 * Call the API with the browser session and return what came back.
 *
 * Sends the session cookie, the grant and CSRF headers when given, and `body` as JSON
 * when it is not undefined. Resolves to `{outcome, status, payload}`. The outcome is
 * what `responseOutcome` decides. The payload is the parsed body, or null when the
 * body is empty or not JSON. A network failure resolves to the "error" outcome with a
 * null status and payload.
 */
export async function requestJson(
  path,
  {method = "GET", body, grantId = null, csrfToken = null} = {},
  fetchImpl = globalThis.fetch,
) {
  const hasBody = body !== undefined;
  const init = {
    method,
    credentials: "same-origin",
    headers: apiHeaders({grantId, csrfToken, hasBody}),
  };
  if (hasBody) {
    init.body = JSON.stringify(body);
  }
  try {
    const response = await fetchImpl(path, init);
    const payload = await readJson(response);
    return {outcome: responseOutcome(response.status, payload), status: response.status, payload};
  } catch {
    return {outcome: "error", status: null, payload: null};
  }
}
