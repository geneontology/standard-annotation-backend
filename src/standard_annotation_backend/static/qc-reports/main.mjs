import {h, render} from "preact";
import {useEffect, useState} from "preact/hooks";
import htm from "htm";
import {
  apiHeaders, errorMessage, grantLabel, grantStorageKey, initialGrant, reportScope,
  responseOutcome,
} from "./session.mjs";

const html = htm.bind(h);
const LOGIN_URL = "/auth/github/login?next=/qc-reports";

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function formatTime(value) {
  return value ? new Date(value).toLocaleString() : "Not yet";
}

function ReportTable({reports}) {
  if (reports.length === 0) {
    return html`<p>No reports</p>`;
  }
  return html`
    <table>
      <thead>
        <tr>
          <th scope="col">Report ID</th>
          <th scope="col">Status</th>
          <th scope="col">Scope</th>
          <th scope="col">Requested by</th>
          <th scope="col">Created</th>
          <th scope="col">Completed</th>
          <th scope="col">Findings available</th>
        </tr>
      </thead>
      <tbody>
        ${reports.map((report) => html`
          <tr key=${report.report_id}>
            <td>${report.report_id}</td>
            <td>${report.status}</td>
            <td>${reportScope(report)}</td>
            <td>${report.requested_by}</td>
            <td>${formatTime(report.created_at)}</td>
            <td>${formatTime(report.completed_at)}</td>
            <td>${report.findings_available ? "Yes" : "No"}</td>
          </tr>`)}
      </tbody>
    </table>`;
}

function GrantChoice({grants, grant, onChoose}) {
  if (grants.length === 0) {
    return html`<p>You have no grants.</p>`;
  }
  if (grants.length === 1) {
    return html`<p>Grant: ${grantLabel(grants[0])}</p>`;
  }
  return html`
    <label>
      Grant
      <select value=${grant?.grant_id ?? ""}
              onChange=${(event) => onChoose(event.target.value)}>
        <option value="" disabled>Choose a grant</option>
        ${grants.map((option) => html`
          <option key=${option.grant_id} value=${option.grant_id}>
            ${grantLabel(option)}
          </option>`)}
      </select>
    </label>`;
}

function Reports({grantId, onGrantRejected, onSignedOut}) {
  const [result, setResult] = useState({state: "loading"});

  useEffect(() => {
    let current = true;
    setResult({state: "loading"});
    (async () => {
      let next;
      try {
        const response = await fetch("/reports/annotation-qc", {
          credentials: "same-origin",
          headers: apiHeaders({grantId}),
        });
        const payload = await readJson(response);
        const outcome = responseOutcome(response.status, payload);
        if (outcome === "ok") {
          next = {state: "ready", reports: payload.items};
        } else if (outcome === "signed-out") {
          if (current) {
            onSignedOut();
          }
          return;
        } else if (outcome === "grant-rejected") {
          if (current) {
            onGrantRejected();
          }
          return;
        } else {
          next = {state: "error", message: errorMessage(payload, "The request failed.")};
        }
      } catch {
        next = {state: "error", message: "The request failed."};
      }
      if (current) {
        setResult(next);
      }
    })();
    return () => {
      current = false;
    };
  }, [grantId]);

  if (result.state === "loading") {
    return html`<p>Loading reports…</p>`;
  }
  if (result.state === "error") {
    return html`<p class="error" role="alert">${result.message}</p>`;
  }
  return html`<${ReportTable} reports=${result.reports} />`;
}

function SignedIn({session, onSignedOut, onReload}) {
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
        setSignOutError(errorMessage(payload, "Sign-out failed."));
      }
    } catch {
      setSignOutError("Sign-out failed.");
    }
  }

  return html`
    <p>
      Signed in as ${user.display_name ?? user.github_login}
      <button type="button" class="secondary" onClick=${signOut}>Sign out</button>
    </p>
    ${signOutError && html`<p class="error" role="alert">${signOutError}</p>`}
    <${GrantChoice} grants=${grants} grant=${grant} onChoose=${choose} />
    ${grant
      ? html`<${Reports} grantId=${grant.grant_id} onGrantRejected=${rejected}
                         onSignedOut=${onSignedOut} />`
      : grants.length > 0 && html`<p>Choose a grant to list reports.</p>`}`;
}

function SignedOut() {
  return html`<p><a class="button" href=${LOGIN_URL}>Sign in with GitHub</a></p>`;
}

function App() {
  const [state, setState] = useState({state: "loading"});
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let current = true;
    (async () => {
      let next;
      try {
        const response = await fetch("/auth/session", {
          credentials: "same-origin",
          headers: apiHeaders(),
        });
        const payload = await readJson(response);
        const outcome = responseOutcome(response.status, payload);
        if (outcome === "ok") {
          next = {state: "signed-in", session: payload};
        } else if (outcome === "signed-out") {
          next = {state: "signed-out"};
        } else {
          next = {state: "error", message: errorMessage(payload, "The request failed.")};
        }
      } catch {
        next = {state: "error", message: "The request failed."};
      }
      if (current) {
        setState(next);
      }
    })();
    return () => {
      current = false;
    };
  }, [reloads]);

  let body;
  if (state.state === "loading") {
    body = html`<p>Loading…</p>`;
  } else if (state.state === "signed-out") {
    body = html`<${SignedOut} />`;
  } else if (state.state === "error") {
    body = html`<p class="error" role="alert">${state.message}</p>`;
  } else {
    body = html`<${SignedIn}
      key=${reloads}
      session=${state.session}
      onSignedOut=${() => setState({state: "signed-out"})}
      onReload=${() => setReloads((count) => count + 1)} />`;
  }
  return html`
    <header>
      <h1>Standard Annotation Backend</h1>
      <ul class="breadcrumbs">
        <li><a href="/docs">Home</a></li>
        <li>QC Reports</li>
      </ul>
    </header>
    <section>
      <h2>QC reports</h2>
      ${body}
    </section>`;
}

render(html`<${App} />`, document.querySelector("#qc-reports"));
