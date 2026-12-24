// End-to-end HA bridge -> real Gateway HTTP service -> recording session host.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const { HomeAssistantService, HTTP_PREFIX } = await import(
  pathToFileURL(join(process.env.REVIEW_ROOT, "openclaw-home-assistant", "src", "http-service.mjs"))
);
async function run(seconds, intervening) {
  const turns = [],
    sessions = new Map();
  let data = {},
    clock = 0;
  const state = {
    read: async (fn) => fn(data),
    transaction: async (fn) => {
      const next = structuredClone(data);
      const reply = await fn(next);
      data = next;
      return reply;
    },
  };
  const host = {
    profile: {
      id: "default",
      agentId: "fixture",
      revision: "r1",
      languages: ["en"],
      defaultLanguage: "en",
    },
    async createSession({ agentId, idempotencyKey }) {
      const key = "agent:" + agentId + ":" + idempotencyKey;
      if (!sessions.has(key))
        sessions.set(key, { key, sessionId: String(sessions.size + 1), lifecycleRevision: "r1" });
      return sessions.get(key);
    },
    async inspectSession(agent, key) {
      return sessions.get(key);
    },
    validateConversation(value) {
      return value;
    },
    assertSessionModel() {},
    async runTurn({ target, conversationId, mode, audience, emit }) {
      turns.push({ conversationId, mode, session: target.sessionId, callerBound: !!audience });
      await emit({ type: "text_delta", message_id: 0, text: "fixture" });
      clock = seconds * 1000;
      return {
        result: { text: "fixture", continue_conversation: false },
        terminal: { continue_conversation: false },
      };
    },
    close() {},
  };
  const service = new HomeAssistantService({ host, state });
  service.bindings.clock = () => clock;
  await service.initialize();
  const client = await service.clients.claim((await service.clients.issue("Test")).pairing_code);
  const server = createServer(async (req, res) => {
    try {
      if (!(await service.handle(req, res))) {
        res.writeHead(404);
        res.end();
      }
    } catch {
      res.destroy();
    }
  });
  try {
    await new Promise((r, j) => {
      server.once("error", j);
      server.listen(0, "127.0.0.1", r);
    });
    const url = "http://127.0.0.1:" + server.address().port + HTTP_PREFIX;
    const child = spawn(process.env.HA_PY, ["-B", join(import.meta.dirname, "history.py")], {
      stdio: ["pipe", "ignore", "inherit"],
      timeout: 30000,
    });
    const exit = new Promise((r, j) => {
      child.once("error", j);
      child.once("exit", r);
    });
    child.stdin.end(JSON.stringify({ url, token: client.client_token, seconds, intervening }) + "\n");
    assert.equal(await exit, 0);
    assert.equal(turns.length, intervening ? 3 : 2);
    console.log(JSON.stringify({ seconds, intervening, turns }));
    return turns.at(-1).callerBound && turns.at(-1).session === turns[0].session;
  } finally {
    server.closeAllConnections();
    await new Promise((r) => server.close(r));
    await service.stop();
  }
}
const ok = [];
for (const [idle, activity] of [
  [899, true],
  [900, false],
  [900, true],
])
  ok.push(await run(idle, activity));
assert.deepEqual(ok, [true, true, true], "a private continuation changed its target");
