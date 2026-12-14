// The API tokens page. A signed-in reader creates bearer tokens under one of their
// authorizations, reads the history of the tokens they have made, and revokes them. A
// new token's secret is shown once, in a dialog, and is kept nowhere else.

import {useEffect, useRef, useState} from "preact/hooks";
import {formatTime} from "../common/format.mjs";
import {html, mountPage, useJson} from "../common/page.mjs";
import {requestJson} from "../common/request.mjs";
import {errorMessage, grantLabel} from "../common/session.mjs";
import {expirationForChoice, tokenStatus} from "./tokens.mjs";

const PATHS = ["/tokens/contexts", "/tokens"];

const CREATE_FAILED = "The token could not be created.";
const REVOKE_FAILED = "The token could not be revoked.";
const HISTORY_FAILED = "The token history could not be read.";
const COPIED = "Token copied. Store it securely now.";
const COPY_FAILED = "The browser could not copy the token. Select and copy it manually.";

const EXPIRATIONS = [
  {value: "week", label: "One week"},
  {value: "month", label: "One month"},
  {value: "year", label: "One year"},
  {value: "custom", label: "Custom"},
];

/**
 * Show a modal `<dialog>` while `open` is true.
 *
 * `onClose` is called each time the dialog closes, whether a button set `open` to
 * false or the reader pressed Escape. The caller then sets `open` to false, so the
 * dialog and its state agree.
 */
function Modal({open, labelId, onClose, children}) {
  const dialog = useRef(null);
  useEffect(() => {
    const element = dialog.current;
    if (open && !element.open) {
      element.showModal();
    } else if (!open && element.open) {
      element.close();
    }
  }, [open]);
  return html`
    <dialog ref=${dialog} aria-labelledby=${labelId} onClose=${onClose}>
      ${children}
    </dialog>`;
}

/**
 * Show a new token's secret once. `onDone` asks to close the dialog, and `onClose` is
 * called when it has closed.
 *
 * `copyResult` is "copied" or "failed" after the reader tries to copy the secret, and
 * null before. The result shows inside the dialog, because the page behind an open
 * modal dialog can't be read.
 */
function SecretDialog({secret, copyResult, onCopy, onDone, onClose}) {
  return html`
    <${Modal} open=${secret !== null} labelId="token-secret-heading" onClose=${onClose}>
      <h2 id="token-secret-heading">Copy your new token</h2>
      <p>
        <strong>This token cannot be shown again.</strong> Store it securely before
        closing this window.
      </p>
      <pre><code>${secret ?? ""}</code></pre>
      <p role="status" aria-live="polite">${copyResult === "copied" ? COPIED : ""}</p>
      <p class="error" role="alert" aria-live="assertive">
        ${copyResult === "failed" ? COPY_FAILED : ""}
      </p>
      <div class="dialog-actions">
        <button type="button" onClick=${onCopy}>Copy token</button>
        <button type="button" class="secondary" onClick=${onDone}>I have stored it</button>
      </div>
    </${Modal}>`;
}

/**
 * Ask the reader to confirm revoking `token`. The dialog is closed while it is null.
 * `error` is why the last attempt failed, shown inside the dialog, or an empty string.
 */
function RevokeDialog({token, busy, error, onConfirm, onClose}) {
  return html`
    <${Modal} open=${token !== null} labelId="revoke-token-heading" onClose=${onClose}>
      <h2 id="revoke-token-heading">Revoke this token?</h2>
      <p>${token?.name}</p>
      <p>
        The token will stop authenticating immediately. Its metadata remains in your
        history.
      </p>
      <p class="error" role="alert" aria-live="assertive">${error}</p>
      <div class="dialog-actions">
        <button type="button" class="danger" disabled=${busy} onClick=${onConfirm}>
          Revoke token
        </button>
        <button type="button" class="secondary" onClick=${onClose}>Cancel</button>
      </div>
    </${Modal}>`;
}

/** Explain authorizations in the same words as their labels. */
function HelpDialog({open, onClose}) {
  return html`
    <${Modal} open=${open} labelId="authorization-help-heading" onClose=${onClose}>
      <h2 id="authorization-help-heading">Authorizations</h2>
      <p>
        An authorization's name says what it allows and which annotations it covers.
        Its first word says what it allows.
      </p>
      <dl>
        <dt>Read</dt>
        <dd>Read the annotations it covers, with their comments and versions.</dd>
        <dt>Edit</dt>
        <dd>
          Create, read, update, and delete the annotations it covers, and propose
          change sets to them.
        </dd>
        <dt>Admin</dt>
        <dd>
          Full control over the annotations it covers, including accepting and
          rejecting change sets.
        </dd>
      </dl>
      <p>The rest of its name says which annotations it covers.</p>
      <dl>
        <dt>Access to all groups</dt>
        <dd>All annotations in SABE.</dd>
        <dt>Access to a group</dt>
        <dd>Annotations owned by that group.</dd>
        <dt>Access to your own annotations in a group</dt>
        <dd>Only the annotations you created in that group.</dd>
      </dl>
      <p>
        An authorization for a group, or for your own annotations in a group, belongs
        to that group. The annotations you create with it are owned by that group.
      </p>
      <p>
        An authorization for all groups belongs to no group. When you create an
        annotation with it, you must say which group owns the annotation.
      </p>
      <div class="dialog-actions">
        <button type="button" class="secondary" onClick=${onClose}>Close</button>
      </div>
    </${Modal}>`;
}

/**
 * The form that creates a token. `onCreate` receives the fields and resolves to true
 * when the token was created, which clears the form.
 */
function CreateForm({contexts, busy, onCreate, onLearnMore}) {
  const [name, setName] = useState("");
  const [assignmentId, setAssignmentId] = useState("");
  const [expiration, setExpiration] = useState("week");
  const [custom, setCustom] = useState("");
  const hasContexts = contexts.length > 0;

  async function submit(event) {
    event.preventDefault();
    if (await onCreate({name, assignmentId, expiration, custom})) {
      setName("");
      setAssignmentId("");
      setExpiration("week");
      setCustom("");
    }
  }

  return html`
    <form class="token-form" onSubmit=${submit}>
      <div class="field">
        <label for="token-name">Token name</label>
        <input
            id="token-name"
            name="name"
            maxlength="200"
            required
            autocomplete="off"
            aria-describedby="token-name-hint"
            value=${name}
            onInput=${(event) => setName(event.target.value)}
        />
        <p id="token-name-hint" class="hint">
          Use a name that identifies the tool or workflow.
        </p>
      </div>
      <div class="field">
        <label for="token-authorization">Authorization</label>
        <select
            id="token-authorization"
            name="assignment_id"
            required
            aria-describedby="token-authorization-hint"
            value=${assignmentId}
            onChange=${(event) => setAssignmentId(event.target.value)}
        >
          ${hasContexts && html`<option value="" disabled>Choose an authorization</option>`}
          ${contexts.map((context) => html`
            <option key=${context.assignment_id} value=${context.assignment_id}>
              ${grantLabel(context)}
            </option>`
          )}
        </select>
        ${hasContexts ? html`
          <p id="token-authorization-hint" class="hint">
            Choose the access this token has. If you don't see the authorization you
            need, ask a SABE administrator to review your access.
          </p>
          <p class="hint">
            <button type="button" class="link-button" onClick=${onLearnMore}>
              Learn more about authorizations
            </button>
          </p>` : html`
          <p id="token-authorization-hint" class="hint">
            You have no current authorizations. Ask a SABE administrator to review your
            access.
          </p>`}
      </div>
      <fieldset>
        <legend>Expiration</legend>
        ${EXPIRATIONS.map(({value, label}) => html`
          <label key=${value}>
            <input
                type="radio"
                name="expiration"
                value=${value}
                checked=${expiration === value}
                onChange=${() => setExpiration(value)}
            /> ${label}
          </label>`
        )}
      </fieldset>
      ${expiration === "custom" && html`
        <div class="field">
          <label for="token-custom-expiration">Custom expiration</label>
          <input
              id="token-custom-expiration"
              type="datetime-local"
              name="custom_expiration"
              required
              aria-describedby="token-custom-expiration-hint"
              value=${custom}
              onInput=${(event) => setCustom(event.target.value)}
          />
          <p id="token-custom-expiration-hint" class="hint">
            Enter the time in your own time zone. Choose a time after now and no more
            than one year away.
          </p>
        </div>`
      }
      <button type="submit" disabled=${busy || !hasContexts}>Create token</button>
    </form>`;
}

/** List the reader's tokens, newest first as the API sends them. */
function TokenHistory({tokens, onRevoke}) {
  if (tokens.length === 0) {
    return html`<p>You have not created any tokens.</p>`;
  }
  return html`
    <div class="table-scroll">
      <table>
        <caption class="visually-hidden">Current and historical API tokens</caption>
        <thead>
        <tr>
          <th scope="col">Name</th>
          <th scope="col">Authorization</th>
          <th scope="col">Created</th>
          <th scope="col">Last used</th>
          <th scope="col">Expires</th>
          <th scope="col">Status</th>
          <th scope="col"><span class="visually-hidden">Actions</span></th>
        </tr>
        </thead>
        <tbody>
        ${tokens.map((token) => html`
          <tr key=${token.token_id}>
            <th scope="row">${token.name}</th>
            <td>${grantLabel(token)}</td>
            <td class="nowrap">${formatTime(token.created_at)}</td>
            <td class="nowrap">
              ${token.last_used_at ? formatTime(token.last_used_at) : "Never"}
            </td>
            <td class="nowrap">${formatTime(token.expires_at)}</td>
            <td>${tokenStatus(token)}</td>
            <td>
              ${!token.revoked_at && html`
                <button
                    type="button"
                    class="link-button danger"
                    aria-label=${`Revoke ${token.name}`}
                    onClick=${() => onRevoke(token)}
                >
                  Revoke
                </button>`
              }
            </td>
          </tr>`
        )}
        </tbody>
      </table>
    </div>`;
}

/**
 * The page once its first reads have arrived. It keeps the token history up to date
 * after each change, and holds a new token's secret only while its dialog is open.
 */
function TokenPage({session, contexts, initialTokens, onOutcome}) {
  const [tokens, setTokens] = useState(initialTokens);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState(null);
  const [copyResult, setCopyResult] = useState(null);
  const [revoking, setRevoking] = useState(null);
  const [revokeBusy, setRevokeBusy] = useState(false);
  const [revokeError, setRevokeError] = useState("");
  const [helpOpen, setHelpOpen] = useState(false);

  // A page the browser hides, or keeps to show again later, forgets the secret.
  useEffect(() => {
    const forget = () => setSecret(null);
    window.addEventListener("pagehide", forget);
    return () => window.removeEventListener("pagehide", forget);
  }, []);

  function clearMessages() {
    setStatus("");
    setError("");
  }

  // Return true when the request succeeded. Otherwise, a sign-in problem goes to the
  // shell, and any other failure goes to `showError`. That is the page's error line
  // unless the caller names another.
  function succeeded({outcome, payload}, fallback, showError = setError) {
    if (outcome === "ok") {
      return true;
    }
    if (outcome === "signed-out" || outcome === "sign-in-again") {
      onOutcome(outcome);
    } else {
      showError(errorMessage(payload, fallback));
    }
    return false;
  }

  async function reloadTokens() {
    const response = await requestJson("/tokens");
    if (!succeeded(response, HISTORY_FAILED)) {
      return false;
    }
    setTokens(response.payload.items);
    return true;
  }

  async function refresh() {
    clearMessages();
    if (await reloadTokens()) {
      setStatus("Token history refreshed.");
    }
  }

  async function create({name, assignmentId, expiration, custom}) {
    clearMessages();
    let expiresAt;
    try {
      expiresAt = expirationForChoice(expiration, new Date(), custom);
    } catch (refused) {
      setError(refused.message);
      return false;
    }
    setCreating(true);
    const response = await requestJson("/tokens", {
      method: "POST",
      body: {name, assignment_id: assignmentId, expires_at: expiresAt},
      csrfToken: session.csrf_token,
    });
    setCreating(false);
    if (!succeeded(response, CREATE_FAILED)) {
      return false;
    }
    setCopyResult(null);
    setSecret(response.payload.token);
    return true;
  }

  async function copySecret() {
    setCopyResult(null);
    try {
      await navigator.clipboard.writeText(secret);
      setCopyResult("copied");
    } catch {
      setCopyResult("failed");
    }
  }

  // The history reloads only once the secret's dialog has closed. A reload that needs
  // a new sign-in replaces the page, and it must not do so while the secret is shown.
  function secretClosed() {
    setSecret(null);
    setCopyResult(null);
    // A page being hidden or unloaded closes the dialog too. It needs no new fetch.
    if (document.visibilityState !== "hidden") {
      reloadTokens();
    }
  }

  function openRevoke(token) {
    setRevokeError("");
    setRevoking(token);
  }

  function closeRevoke() {
    setRevoking(null);
    setRevokeError("");
  }

  async function revoke() {
    if (revoking === null) {
      return;
    }
    clearMessages();
    setRevokeError("");
    setRevokeBusy(true);
    const path = `/tokens/${encodeURIComponent(revoking.token_id)}`;
    const response = await requestJson(path, {
      method: "DELETE",
      csrfToken: session.csrf_token,
    });
    setRevokeBusy(false);
    if (!succeeded(response, REVOKE_FAILED, setRevokeError)) {
      return;
    }
    closeRevoke();
    setStatus("Token revoked.");
    await reloadTokens();
  }

  return html`
    <h2>Create a token</h2>
    <${CreateForm}
        contexts=${contexts}
        busy=${creating}
        onCreate=${create}
        onLearnMore=${() => setHelpOpen(true)}
    />
    <p role="status" aria-live="polite">${status}</p>
    <p class="error" role="alert" aria-live="assertive">${error}</p>
    <div class="history-heading">
      <h2>Token history</h2>
      <button type="button" class="secondary" onClick=${refresh}>Refresh</button>
    </div>
    <${TokenHistory} tokens=${tokens} onRevoke=${openRevoke}/>
    <${SecretDialog}
        secret=${secret}
        copyResult=${copyResult}
        onCopy=${copySecret}
        onDone=${() => setSecret(null)}
        onClose=${secretClosed}
    />
    <${RevokeDialog}
        token=${revoking}
        busy=${revokeBusy}
        error=${revokeError}
        onConfirm=${revoke}
        onClose=${closeRevoke}
    />
    <${HelpDialog} open=${helpOpen} onClose=${() => setHelpOpen(false)}/>`;
}

function TokenManagement({session, onOutcome}) {
  const result = useJson(PATHS, {onOutcome});
  if (result.state === "loading") {
    return html`<p>Loading your tokens…</p>`;
  }
  if (result.state === "error") {
    return html`<p class="error" role="alert">${result.message}</p>`;
  }
  const [contexts, tokens] = result.payloads;
  return html`
    <${TokenPage}
        session=${session}
        contexts=${contexts.items}
        initialTokens=${tokens.items}
        onOutcome=${onOutcome}
    />`;
}

mountPage(TokenManagement, {title: "API tokens", grantChoice: false});
