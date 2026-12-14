import assert from "node:assert/strict";
import test from "node:test";
import {requestJson} from "../../src/standard_annotation_backend/static/common/request.mjs";

function fakeFetch(respond) {
  const calls = [];
  const fetchImpl = async (path, init) => {
    calls.push({path, init});
    return respond();
  };
  return {calls, fetchImpl};
}

test("a request sends the session cookie, its headers, and a JSON body", async () => {
  const {calls, fetchImpl} = fakeFetch(() => Response.json({token: "t"}, {status: 201}));
  const result = await requestJson("/tokens", {method: "POST", body: {name: "n"}, csrfToken: "sabe_csrf_x"},
                                   fetchImpl);
  assert.deepEqual(result, {outcome: "ok", status: 201, payload: {token: "t"}});
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.credentials, "same-origin");
  assert.equal(calls[0].init.body, JSON.stringify({name: "n"}));
  assert.deepEqual(calls[0].init.headers, {
    Accept: "application/json", "Content-Type": "application/json", "X-CSRF-Token": "sabe_csrf_x",
  });
});

test("a response without a JSON body has a null payload", async () => {
  const noContent = fakeFetch(() => new Response(null, {status: 204}));
  assert.deepEqual(await requestJson("/tokens/t1", {method: "DELETE"}, noContent.fetchImpl),
                   {outcome: "ok", status: 204, payload: null});
  const proxyPage = fakeFetch(() => new Response("<html>Bad gateway</html>", {status: 502}));
  assert.deepEqual(await requestJson("/tokens", {}, proxyPage.fetchImpl),
                   {outcome: "error", status: 502, payload: null});
});

test("a network failure is an error, so no page waits forever", async () => {
  const offline = fakeFetch(() => {
    throw new TypeError("Failed to fetch");
  });
  assert.deepEqual(await requestJson("/auth/session", {}, offline.fetchImpl),
                   {outcome: "error", status: null, payload: null});
});
