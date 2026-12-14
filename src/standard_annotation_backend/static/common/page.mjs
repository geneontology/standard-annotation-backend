// The page shell that every SABE page shares, and the way its pages read the API. The
// shell shows the header and the site's navigation, signs the reader in and out, and,
// on pages that read under one authorization, lets the reader choose it. A page module
// passes its body component to `mountPage`.

import {h, render} from "preact";
import {useEffect, useRef, useState} from "preact/hooks";
import htm from "htm";
import {requestJson} from "./request.mjs";
import {
  afterGrantRejected,
  errorMessage,
  grantLabel,
  grantStorageKey,
  initialGrant,
  navLinks,
  settleResponses,
  signInUrl,
} from "./session.mjs";

/** Write Preact elements as tagged templates, such as html`<p>${text}</p>`. */
export const html = htm.bind(h);

const REQUEST_FAILED = "The request failed.";
const SIGN_OUT_FAILED = "Sign-out failed.";
const REFUSED_AGAIN = "SABE refused the chosen authorization again, so reload the page to try again.";

/**
 * Read JSON from several API paths together, again whenever the paths or `grantId`
 * change.
 *
 * `grantId` names the authorization to read under, or is null to name none. Returns
 * one of these:
 * - `{state: "loading"}`;
 * - `{state: "ready", payloads}`, with one payload for each path, in order;
 * - `{state: "error", message, code}`, with the first failure's message and error code.
 *
 * When a response needs the shell to act, `onOutcome` is called with "signed-out",
 * "sign-in-again", or "grant-rejected". The result then stays "loading", because the
 * shell replaces the body or reloads the session.
 */
export function useJson(paths, {grantId = null, onOutcome}) {
  const [result, setResult] = useState({state: "loading"});
  const key = paths.join("\n");

  useEffect(() => {
    let current = true;
    setResult({state: "loading"});
    Promise.all(paths.map((path) => requestJson(path, {grantId}))).then((responses) => {
      if (!current) {
        return;
      }
      const settled = settleResponses(responses, REQUEST_FAILED);
      if (settled.state === "handed-off") {
        onOutcome(settled.outcome);
        return;
      }
      setResult(settled);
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
      <p class="site-name">Standard Annotation Backend</p>
      <nav>
        ${navLinks(location.pathname).map((link) => html`
          <a key=${link.href} href=${link.href}
             aria-current=${link.current}>${link.label}</a>`)}
      </nav>
      ${account}
    </header>
    <main>
      <h1>${title}</h1>
      ${children}
    </main>`;
}

/** Link to GitHub sign-in, which returns to this page afterwards. */
function SignInLink() {
  const href = signInUrl(location.pathname + location.search);
  return html`<p><a class="button" href=${href}>Sign in with GitHub</a></p>`;
}

function GrantChoice({grants, grant, onChoose}) {
  if (grants.length === 0) {
    return html`<p>You have no authorizations, so there is nothing to show.</p>`;
  }
  if (grants.length === 1) {
    return html`<p>Authorization: ${grantLabel(grants[0])}</p>`;
  }
  return html`
    <p>
      <label>
        Authorization
        <select
            value=${grant?.grant_id ?? ""}
            onChange=${(event) => onChoose(event.target.value)}
        >
          <option value="" disabled>Choose an authorization</option>
          ${grants.map((option) => html`
            <option
                key=${option.grant_id}
                value=${option.grant_id}
            >
              ${grantLabel(option)}
            </option>`)}
        </select>
      </label>
    </p>`;
}

/**
 * Return the ID of the authorization to start with, or null when the reader must
 * choose one. A remembered choice that the session no longer offers is forgotten.
 */
function startingGrantId(grants, storageKey) {
  const remembered = localStorage.getItem(storageKey);
  const chosen = initialGrant(grants, remembered);
  if (remembered !== null && chosen === null) {
    localStorage.removeItem(storageKey);
  }
  return chosen?.grant_id ?? null;
}

/**
 * Show a page whose reader has a session. That covers the signed-in and sign-in-again
 * states.
 */
function SignedIn(
  {
    session,
    signInAgain,
    title,
    grantChoice,
    Body,
    onSignedOut,
    onSignInAgain,
    onGrantRejected,
  }
) {
  const {user, grants} = session;
  const storageKey = grantStorageKey(user.user_id);
  const [grantId, setGrantId] = useState(() => grantChoice ? startingGrantId(grants, storageKey) : null);
  const grant = grantChoice ? (grants.find((option) => option.grant_id === grantId) ?? null) : null;
  const [signOutError, setSignOutError] = useState(null);

  function choose(id) {
    localStorage.setItem(storageKey, id);
    setGrantId(id);
  }

  function onOutcome(outcome) {
    if (outcome === "signed-out") {
      onSignedOut();
    } else if (outcome === "sign-in-again") {
      onSignInAgain();
    } else if (outcome === "grant-rejected") {
      localStorage.removeItem(storageKey);
      onGrantRejected(grantId);
    }
  }

  async function signOut() {
    setSignOutError(null);
    const {outcome, payload} = await requestJson("/auth/session", {
      method: "DELETE", csrfToken: session.csrf_token,
    });
    if (outcome === "ok" || outcome === "signed-out") {
      onSignedOut();
    } else {
      setSignOutError(errorMessage(payload, SIGN_OUT_FAILED));
    }
  }

  const account = html`
    <div class="account">
      <p>
        Signed in as ${user.display_name ?? user.github_login}
        <button type="button" class="secondary" onClick=${signOut}>Sign out</button>
      </p>
      ${signOutError && html`<p class="error" role="alert">${signOutError}</p>`}
      ${grantChoice && html`
        <${GrantChoice} grants=${grants} grant=${grant} onChoose=${choose}/>`}
    </div>`;

  let body = null;
  if (signInAgain) {
    body = html`
      <p>This page needs a recent GitHub sign-in.</p>
      <${SignInLink}/>`;
  } else if (!grantChoice) {
    body = html`
      <${Body}
          session=${session}
          grant=${null}
          grantId=${null}
          onOutcome=${onOutcome}
      />`;
  } else if (grant) {
    // A new authorization gives the body a fresh start, so it reads the API again.
    body = html`
      <${Body}
          key=${grant.grant_id}
          session=${session}
          grant=${grant}
          grantId=${grant.grant_id}
          onOutcome=${onOutcome}
      />`;
  } else if (grants.length > 0) {
    body = html`<p>Choose an authorization to continue.</p>`;
  }
  return html`
    <${Layout} title=${title} account=${account}>${body}</${Layout}>`;
}

/**
 * Hold the page's state: loading, signed-out, signed-in, sign-in-again, or error.
 * The signed-in and sign-in-again states keep the session, so the header still shows
 * who is signed in.
 */
function App({Body, title, grantChoice}) {
  const [state, setState] = useState({state: "loading"});
  const [reloads, setReloads] = useState(0);
  // The authorizations the API refused during this visit. They are kept here, above
  // the session, so that reloading the session doesn't forget them.
  const rejectedIds = useRef([]);

  useEffect(() => {
    let current = true;
    requestJson("/auth/session").then(({outcome, payload}) => {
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
  // signed-in page never starts again with the old session's authorizations.
  function reload() {
    setState({state: "loading"});
    setReloads((count) => count + 1);
  }

  function signInAgain() {
    setState((previous) => (previous.state === "signed-in" ? {
      state: "sign-in-again", session: previous.session
    } : previous));
  }

  // The first refusal of an authorization reloads the session, which may offer
  // different ones. A second refusal of the same one shows an error instead, so the
  // page cannot reload forever.
  function grantRejected(grantId) {
    const decision = afterGrantRejected(rejectedIds.current, grantId);
    rejectedIds.current = decision.rejectedIds;
    if (decision.action === "reload") {
      reload();
    } else {
      setState({state: "error", message: REFUSED_AGAIN});
    }
  }

  if (state.state === "signed-in" || state.state === "sign-in-again") {
    return html`
      <${SignedIn}
          key=${reloads}
          session=${state.session}
          signInAgain=${state.state === "sign-in-again"}
          title=${title}
          grantChoice=${grantChoice}
          Body=${Body}
          onSignedOut=${() => setState({state: "signed-out"})}
          onSignInAgain=${signInAgain}
          onGrantRejected=${grantRejected}
      />`;
  }
  let body;
  if (state.state === "loading") {
    body = html`<p>Loading…</p>`;
  } else if (state.state === "signed-out") {
    body = html`
      <${SignInLink}/>`;
  } else {
    body = html`<p class="error" role="alert">${state.message}</p>`;
  }
  return html`
    <${Layout} title=${title}>${body}</${Layout}>`;
}

/**
 * Show a SABE page: the shared header, the page's heading, and the page's body.
 *
 * `title` is the page's `<h1>` heading, which names the page. The browser's window
 * title stays the one in the page's template. The header names the site, links to
 * SABE's pages, says who is signed in, and signs out. A signed-out reader sees a link
 * to sign in with GitHub, which returns to the same page afterwards.
 *
 * With `grantChoice` true, the header also offers the reader's authorizations, and the
 * body renders once one is chosen. With it false, the body renders as soon as the
 * session loads.
 *
 * The body is rendered as `<Body session grant grantId onOutcome />`:
 * - `session` is what `/auth/session` returns, with the user, their authorizations as
 *   `grants`, and the CSRF value;
 * - `grant` is the chosen authorization as the session lists it, and `grantId` is its
 *   ID. Both are null when `grantChoice` is false;
 * - `onOutcome` hands the shell an outcome that it handles. "signed-out" shows the
 *   signed-out state. "sign-in-again" replaces the body with a link to sign in again.
 *   "grant-rejected" forgets the chosen authorization and reloads the session.
 *
 * The page mounts on the template's `<div id="page">` element. The header comes first,
 * followed by a `<main>` element that holds the heading and the body.
 */
export function mountPage(Body, {title, grantChoice}) {
  const app = html`
    <${App} Body=${Body} title=${title} grantChoice=${grantChoice}/>`;
  render(app, document.querySelector("#page"));
}
