// The header, session, and grant handling that every QC report page shares, and the
// way its pages read the API. A page module passes its body component to `mountPage`.

import {h, render} from "preact";
import {useEffect, useState} from "preact/hooks";
import htm from "htm";
import {
  apiHeaders,
  errorMessage,
  grantLabel,
  grantStorageKey,
  initialGrant,
  responseOutcome,
  signInUrl,
} from "./session.mjs";

/** Write Preact elements as tagged templates, such as html`<p>${text}</p>`. */
export const html = htm.bind(h);

const REQUEST_FAILED = "The request failed.";
const SIGN_OUT_FAILED = "Sign-out failed.";

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/**
 * Read JSON from the API, using the browser session and the chosen grant.
 *
 * Resolves to `{outcome, payload}`. The outcome is what `responseOutcome` decides for
 * the response. The payload is the parsed body, or null when the body is not JSON. A
 * network failure resolves to the "error" outcome with a null payload.
 */
export async function getJson(path, grantId) {
  try {
    const response = await fetch(path, {
      credentials: "same-origin",
      headers: apiHeaders({grantId}),
    });
    const payload = await readJson(response);
    return {outcome: responseOutcome(response.status, payload), payload};
  } catch {
    return {outcome: "error", payload: null};
  }
}

/**
 * Read JSON from several API paths together, again whenever the paths or grant change.
 *
 * Returns one of these:
 * - `{state: "loading"}`;
 * - `{state: "ready", payloads}`, with one payload for each path, in order;
 * - `{state: "error", message, code}`, with the first failure's message and error code.
 *
 * When any path answers that the user is signed out, `onSignedOut` is called. When the
 * grant is rejected, `onGrantRejected` is called. The result then stays "loading",
 * because the page either shows its signed-out state or reloads the session.
 */
export function useJson(paths, grantId, {onSignedOut, onGrantRejected}) {
  const [result, setResult] = useState({state: "loading"});
  const key = paths.join("\n");

  useEffect(() => {
    let current = true;
    setResult({state: "loading"});
    Promise.all(paths.map((path) => getJson(path, grantId))).then((responses) => {
      if (!current) {
        return;
      }
      const outcomes = responses.map((response) => response.outcome);
      if (outcomes.includes("signed-out")) {
        onSignedOut();
        return;
      }
      if (outcomes.includes("grant-rejected")) {
        onGrantRejected();
        return;
      }
      const failed = responses.find((response) => response.outcome !== "ok");
      if (failed) {
        setResult({
          state: "error",
          message: errorMessage(failed.payload, REQUEST_FAILED),
          code: failed.payload?.error?.code ?? null,
        });
        return;
      }
      setResult({
        state: "ready",
        payloads: responses.map((response) => response.payload)
      });
    });
    return () => {
      current = false;
    };
  }, [key, grantId]);

  return result;
}

function Layout({title, account = null, children}) {
  return html`
    <header class="page-header">
      <p class="site-name"><a href="/qc-reports">Standard Annotation Backend</a></p>
      ${account}
    </header>
    <h1>${title}</h1>
    ${children}`;
}

function GrantChoice({grants, grant, onChoose}) {
  if (grants.length === 0) {
    return html`<p>You have no grants, so you cannot read QC reports.</p>`;
  }
  if (grants.length === 1) {
    return html`<p>Grant: ${grantLabel(grants[0])}</p>`;
  }
  return html`
    <p>
      <label>
        Grant
        <select
            value=${grant?.grant_id ?? ""}
            onChange=${(event) => onChoose(event.target.value)}
        >
          <option value="" disabled>Choose a grant</option>
          ${grants.map((option) => html`
            <option
                key=${option.grant_id}
                value=${option.grant_id}
            >
              ${grantLabel(option)}
            </option>`
          )}
        </select>
      </label>
    </p>`;
}

function SignedIn({session, title, Body, onSignedOut, onReload}) {
  const {user, grants} = session;
  const key = grantStorageKey(user.user_id);
  const [grantId, setGrantId] = useState(() => {
    const remembered = localStorage.getItem(key);
    const chosen = initialGrant(grants, remembered);
    if (remembered !== null && chosen === null) {
      localStorage.removeItem(key);
    }
    return chosen?.grant_id ?? null;
  });
  const grant = grants.find((option) => option.grant_id === grantId) ?? null;
  const [signOutError, setSignOutError] = useState(null);

  function choose(id) {
    localStorage.setItem(key, id);
    setGrantId(id);
  }

  function rejected() {
    localStorage.removeItem(key);
    onReload();
  }

  async function signOut() {
    setSignOutError(null);
    try {
      const response = await fetch("/auth/session", {
        method: "DELETE",
        credentials: "same-origin",
        headers: apiHeaders({csrfToken: session.csrf_token}),
      });
      const payload = await readJson(response);
      const outcome = responseOutcome(response.status, payload);
      if (outcome === "ok" || outcome === "signed-out") {
        onSignedOut();
      } else {
        setSignOutError(errorMessage(payload, SIGN_OUT_FAILED));
      }
    } catch {
      setSignOutError(SIGN_OUT_FAILED);
    }
  }

  const account = html`
    <div class="account">
      <p>
        Signed in as ${user.display_name ?? user.github_login}.
        <button type="button" class="secondary" onClick=${signOut}>Sign out</button>
      </p>
      ${signOutError && html`<p class="error" role="alert">${signOutError}</p>`}
      <${GrantChoice} grants=${grants} grant=${grant} onChoose=${choose}/>
    </div>`;

  let body = null;
  if (grant) {
    // A new grant gives the body a fresh start, so it reads the API again.
    body = html`
      <${Body}
          key=${grant.grant_id}
          grant=${grant}
          grantId=${grant.grant_id}
          onSignedOut=${onSignedOut}
          onGrantRejected=${rejected}
      />`;
  } else if (grants.length > 0) {
    body = html`<p>Choose a grant to read QC reports.</p>`;
  }
  return html`
    <${Layout} title=${title} account=${account}>${body}</${Layout}>`;
}

function App({Body, title}) {
  const [state, setState] = useState({state: "loading"});
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let current = true;
    getJson("/auth/session", null).then(({outcome, payload}) => {
      if (!current) {
        return;
      }
      if (outcome === "ok") {
        setState({state: "signed-in", session: payload});
      } else if (outcome === "signed-out") {
        setState({state: "signed-out"});
      } else {
        setState({state: "error", message: errorMessage(payload, REQUEST_FAILED)});
      }
    });
    return () => {
      current = false;
    };
  }, [reloads]);

  // A reload shows the loading state until the new session arrives. That way, the
  // signed-in page never starts again with the old session's grants.
  function reload() {
    setState({state: "loading"});
    setReloads((count) => count + 1);
  }

  if (state.state === "signed-in") {
    return html`
      <${SignedIn}
          key=${reloads}
          session=${state.session}
          title=${title}
          Body=${Body}
          onSignedOut=${() => setState({state: "signed-out"})}
          onReload=${reload}
      />`;
  }
  let body;
  if (state.state === "loading") {
    body = html`<p>Loading…</p>`;
  } else if (state.state === "signed-out") {
    const href = signInUrl(location.pathname + location.search);
    body = html`<p><a class="button" href=${href}>Sign in with GitHub</a></p>`;
  } else {
    body = html`<p class="error" role="alert">${state.message}</p>`;
  }
  return html`
    <${Layout} title=${title}>${body}</${Layout}>`;
}

/**
 * Show a QC report page: the shared header, the page's heading, and the page's body.
 *
 * `title` is the page's `<h1>` heading, which names the page. The browser's window
 * title stays the one in the page's template. The header names the site and links to
 * the report list, says who is signed in, offers the user's grants, and signs out.
 *
 * The body is rendered as `<Body grant grantId onSignedOut onGrantRejected />` once a
 * grant is chosen, where `grant` is the chosen grant as `/auth/session` lists it. The
 * body calls `onSignedOut` after any `401`, and `onGrantRejected` when the API no
 * longer offers the grant. A signed-out visitor sees a link to sign in with GitHub,
 * which returns to the same page afterwards.
 */
export function mountPage(Body, {title}) {
  render(html`
    <${App} Body=${Body} title=${title}/>`, document.querySelector("#qc-reports"));
}
