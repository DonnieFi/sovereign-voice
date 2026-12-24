// Characterize G2 and G3 in memory. Use --fixed to check the corrected behavior.
const fixed = process.argv.includes("--fixed");
import assert from "node:assert/strict";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { Readable } from "node:stream";
import { EventEmitter } from "node:events";
const load = (name) =>
  import(pathToFileURL(join(process.env.REVIEW_ROOT, "openclaw-home-assistant", "src", name + ".mjs")));
const { HomeAssistantService, HTTP_PREFIX } = await load("http-service");
const { requestId } = await load("request-identity");
const { Jobs } = await load("jobs");
function fixture() {
  let data = {},
    ms = 1000000000,
    fail = false;
  const state = {
    async read(f) {
      return f(data);
    },
    async transaction(f) {
      if (fail) throw Object.assign(new Error("fixture storage unavailable"), { code: "EIO" });
      const next = structuredClone(data);
      const value = await f(next);
      data = next;
      return value;
    },
  };
  const opts = { state, agentId: "agent", profileId: "profile", clock: () => ms, maxPerClient: 1 };
  const input = (run) => ({
    principal: "client",
    requestId: requestId(ms),
    kind: "turn",
    payload: { text: "fixture" },
    profileRevision: "r1",
    run,
  });
  return {
    opts,
    jobs: new Jobs(opts),
    input,
    advance: (n) => (ms += n),
    fail: (value) => (fail = value),
  };
}
{
  const { jobs, input, advance, fail, opts } = fixture();
  let calls = 0;
  const rec = await jobs.admit(
    input(async () => {
      calls++;
    }),
  );
  fail(true);
  jobs.start("client", rec.job_id);
  await assert.rejects(jobs.wait("client", rec.job_id), { code: "EIO" });
  fail(false);
  const attempt = async (manager) =>
    manager.admit(input(async () => {})).then(
      () => "admitted",
      (e) => e.code,
    );
  if (fixed) {
    assert.equal((await jobs.status("client", rec.job_id)).status, "interrupted");
    assert.equal(calls, 0);
    assert.equal(await attempt(jobs), "admitted");
    await jobs.stop();
    advance(25 * 3600000);
    const reload = new Jobs(opts);
    await assert.rejects(reload.status("client", rec.job_id), { code: "job_not_found" });
    assert.equal(await attempt(reload), "admitted");
    await reload.stop();
    console.log("G2 passed. Failed persistence freed the slot and preserved uncertainty.");
  } else {
    assert.equal((await jobs.status("client", rec.job_id)).status, "accepted");
    assert.equal(await attempt(jobs), "job_capacity");
    assert.equal(calls, 0);
    advance(25 * 3600000);
    assert.equal((await jobs.status("client", rec.job_id)).status, "accepted");
    assert.equal(await attempt(jobs), "job_capacity");
    await jobs.stop();
    const reload = new Jobs(opts);
    assert.equal(await attempt(reload), "job_capacity");
    console.log("G2 reproduced. Idle after failed writes, yet capacity remains occupied after reload.");
    await reload.stop();
  }
}
const httpFixture = (initial = {}) => {
  let data = structuredClone(initial);
  let number = 0;
  const state = {
    read: async (fn) => fn(data),
    transaction: async (fn) => {
      const next = structuredClone(data);
      const ret = await fn(next);
      data = next;
      return ret;
    },
  };
  const sessions = new Map();
  const host = {
    profile: { agentId: "a", id: "default", revision: "r1", languages: ["en"], defaultLanguage: "en" },
    async inspectSession(_, key) {
      return sessions.get(key);
    },
    async createSession({ agentId, idempotencyKey }) {
      const key = "agent:" + agentId + ":" + idempotencyKey;
      if (!sessions.has(key))
        sessions.set(key, { key, sessionId: String(++number), lifecycleRevision: "r1" });
      return sessions.get(key);
    },
    validateConversation(v) {
      return v;
    },
    close() {},
    async runTurn({ conversationId }) {
      if (fixed && conversationId === "second") return { result: { text: "ok" } };
      throw Error("unexpected dispatch");
    },
  };
  return { host, state, sessions };
};
{
  const { host, state } = httpFixture();
  const service = new HomeAssistantService({ host, state, jobsOptions: { maxJobMs: 20, maxActive: 1 } });
  await service.initialize();
  const pair = async () => service.clients.claim((await service.clients.issue("Fixture")).pairing_code);
  const first = await pair(),
    second = await pair();
  async function submit(client, id) {
    const binding = await service.bindings.open({
      principal: client.client_id,
      haConversationId: id,
      mode: "per_conversation",
    });
    const input = {
      protocol_major: 1,
      profile_revision: "r1",
      request_id: requestId(),
      conversation_handle: binding.conversation_handle,
      text: "fixture",
    };
    const authorization = "Bearer " + client.client_token;
    const req = Object.assign(Readable.from([Buffer.from(JSON.stringify(input))]), {
      method: "POST",
      url: HTTP_PREFIX + "/turns",
      rawHeaders: ["Authorization", authorization],
      headers: { authorization },
    });
    const res = Object.assign(new EventEmitter(), {
      writeHead(code) {
        this.statusCode = code;
      },
      flushHeaders() {
        this.headersSent = true;
      },
      write() {
        return true;
      },
      end(value) {
        this.writableEnded = true;
        if (value) this.body = JSON.parse(value);
      },
    });
    await service.handle(req, res);
    return [res.statusCode, res.body?.code];
  }
  const snap = service.inference.snapshot.bind(service.inference);
  service.inference.snapshot = async () => {
    const current = await snap();
    await service.clients.revoke(first.client_id);
    return current;
  };
  const revoked = await submit(first, "first");
  service.inference.snapshot = snap;
  await new Promise((r) => setTimeout(r, 150));
  const status = (await service.jobs.diagnostics())[0];
  const other = await submit(second, "second");
  assert.equal(revoked[0], 401);
  if (fixed) {
    assert.equal(status, undefined);
    assert.equal(other[0], 200);
    assert.equal((await service.jobs.diagnostics())[0].status, "completed");
    console.log("G3 passed. Revocation left the slot available for another client.");
  } else {
    assert.equal(other[0], 429);
    assert.equal(status.status, "accepted");
    assert.equal(other[1], "job_capacity");
    console.log(
      "G3 reproduced. The revoked turn held the slot for a different client beyond the job deadline.",
    );
  }
  await service.stop();
}
