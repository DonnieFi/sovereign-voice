// Local checks only. Use clean copies of the pinned revisions and synthetic data.
import { gen, property } from "@anomaly/tear/pbt";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";

const root = resolve(process.env.REVIEW_ROOT);
const load = (path) => import(pathToFileURL(join(root, path)));
const gw = (path) => load("openclaw-home-assistant/src/" + path + ".mjs");
const { SessionBindings } = await gw("session-bindings");
const { Jobs } = await gw("jobs");
const { resolveProfile } = await gw("profile");
const { requestId } = await gw("request-identity");
const { PuckAdapter } = await load("sovereign-voice/integrations/openclaw-puck-node/adapter.mjs");
const failureDir = mkdtempSync(join(tmpdir(), "voice-tear-cases-"));
const seed = 20261212;
const results = [];
const children = [];
function peer(python, kind) {
  const proc = spawn(python, ["-B", join(import.meta.dirname, "fixtures.py"), kind], {
    stdio: ["pipe", "pipe", "inherit"],
  });
  const result = new Promise((resolve, reject) => {
    proc.once("error", reject);
    proc.once("exit", (n, signal) => resolve(n ?? signal));
  });
  const lines = createInterface({ input: proc.stdout })[Symbol.asyncIterator]();
  children.push({ proc, result });
  return async (example) => {
    proc.stdin.write(JSON.stringify(example) + "\n");
    const { value, done } = await lines.next();
    if (done) throw Error("fixture process ended unexpectedly");
    return JSON.parse(value);
  };
}
async function check(name, count, generated, predicate) {
  const prop = property(generated, predicate);
  const options = {
    name,
    seed,
    maxRuns: count,
    failureDir,
    env: {},
    maxShrinkTrials: 500,
    maxShrinkStalls: 200,
    slowCaseMs: 10000,
  };
  let report;
  try {
    report = await prop.run(options);
  } catch (e) {
    if (e.propertyReport?.failure?.verdict !== "AssertionFailed") throw e;
    report = e.propertyReport;
  }
  const item = { name, seed, outcome: report.status, validRuns: report.runs };
  if (report.failure) {
    const f = report.failure;
    if (!f.token || !f.args) throw Error("missing failure data");
    Object.assign(item, { minimalInput: f.args[0], message: f.message.split("\n")[0], replay: f.token });
    let repeated;
    try {
      await prop.run({ ...options, replay: f.token });
    } catch (err) {
      repeated = err.propertyReport?.failure;
    }
    assert.equal(repeated?.verdict, f.verdict, "failed to replay " + name);
    assert.deepEqual(repeated?.args, f.args);
    assert.equal(repeated?.message, f.message);
    item.replayed = true;
  }
  results.push(item);
  console.log(JSON.stringify(item));
}
function memory() {
  let data = {};
  return {
    read: async (fn) => fn(data),
    transaction: async (fn) => {
      const next = structuredClone(data);
      const value = await fn(next);
      data = next;
      return value;
    },
  };
}
function bindings() {
  const sessions = new Map();
  let now = 0;
  const host = {
    async inspectSession(_, key) {
      return sessions.get(key);
    },
    async createSession({ agentId, idempotencyKey }) {
      const key = "agent:" + agentId + ":" + idempotencyKey;
      if (!sessions.has(key))
        sessions.set(key, { key, sessionId: "session-" + sessions.size, lifecycleRevision: "r1" });
      return sessions.get(key);
    },
    validateConversation(v) {
      return v;
    },
  };
  const manager = new SessionBindings({
    agentId: "fixture",
    profileId: "default",
    profileRevision: "r1",
    host,
    state: memory(),
    clock: () => now,
  });
  const open = async (id, mode, caller) => {
    const opened = await manager.open({ principal: "fixture", haConversationId: id, mode, caller });
    return manager.resolve("fixture", opened.conversation_handle, caller);
  };
  return { open, manager, sessions, at: (t) => (now = t) };
}
const timing = gen.record({ seconds: gen.int(0, 1800), intervening: gen.int(0, 5) });
async function main() {
  const ha = peer(process.env.HA_PY, "ha");
  const node = peer(process.env.ESP_PY, "node");
  await check(
    "H6 private continuation never silently joins persistent history",
    500,
    timing,
    async (v) => {
      const actual = await ha(v);
      if (actual.error && !actual.dispatched) return;
      const test = bindings();
      const requests = [];
      for (const call of actual.opened) {
        if (requests.length) test.at(v.seconds * 1000);
        requests.push(await test.open(call.id, call.mode, call.caller));
      }
      const resumed = requests.filter((item) => item.haConversationId === "sticky-id").at(-1);
      const other = requests.find((item) => item.haConversationId !== "sticky-id");
      if (other)
        assert.notEqual(
          resumed.target.key,
          other.target.key,
          "private follow-up joins the other persistent target",
        );
      assert.equal(resumed.mode, "per_conversation", "history mode changed");
      assert.equal(resumed.target.key, requests[0].target.key, "original history lost");
    },
  );
  await check("H6 changed pairing cannot inherit a stale ID", 500, timing, async (v) => {
    const observed = await ha({ ...v, pairChanged: true });
    assert.equal(observed.dispatched, 0, "follow-up submitted on the replacement pairing");
  });
  for (const mode of ["per_conversation", "persistent"]) {
    await check("G1 replaced target rejected in " + mode, 500, timing, async (v) => {
      const t = bindings();
      const orig = await t.open("first", mode);
      t.at(v.seconds * 1000);
      const key = mode === "persistent" ? "agent:fixture:other" : orig.target.key;
      t.sessions.set(key, { key, sessionId: "replacement", lifecycleRevision: "r2" });
      if (mode === "persistent")
        await t.manager.rebindPersistent({
          expectedRevision: (await t.manager.describePersistent()).binding_revision,
          sessionKey: key,
        });
      for (let j = 0; j < v.intervening; j++) await t.open("other-" + j, mode);
      const next = await t.open("first", mode).catch((err) => {
        if (["persistent_binding_changed", "session_missing_or_replaced"].includes(err.code))
          return null;
        throw err;
      });
      assert.ok(
        !next || next.target.sessionId === orig.target.sessionId,
        "replacement used by the old conversation",
      );
    });
  }
  await check("G1 unchanged native sessions retain their history", 500, timing, async (v) => {
    const t = bindings();
    const orig = await t.open("first", "per_conversation");
    t.at(v.seconds * 1000);
    for (let j = 0; j < v.intervening; j++) await t.open("other-" + j, "per_conversation");
    const next = await t.open("first", "per_conversation");
    assert.deepEqual(next.target, orig.target);
  });
  function jobs() {
    let now = 1_000_000_000;
    const manager = new Jobs({
      state: memory(),
      agentId: "fixture",
      profileId: "default",
      clock: () => now,
    });
    const input = {
      principal: "a",
      requestId: requestId(now),
      kind: "turn",
      profileRevision: "r1",
      payload: { text: "fixture" },
    };
    return { manager, input, advance: (n) => (now += n) };
  }
  await check("G4 expired results cannot be replayed", 250, gen.int(0, 7200000), async (elapsed) => {
    const { manager, input, advance } = jobs();
    try {
      const j = await manager.admit({
        ...input,
        run: async ({ emit }) => {
          await emit({ type: "text_delta", text: "fixture reply" });
          return { result: { text: "fixture reply" } };
        },
      });
      manager.start("a", j.job_id);
      await manager.wait("a", j.job_id);
      advance(elapsed);
      const status = await manager.status("a", j.job_id);
      assert.equal(status.status, "completed");
      assert.equal(status.result_recoverable, elapsed < 3600000);
      let got = "";
      try {
        for await (const e of manager.events("a", j.job_id)) if (e.type === "text_delta") got += e.text;
      } catch (e) {
        if (e.code !== "replay_unavailable") throw e;
      }
      assert.equal(got, elapsed < 3600000 ? "fixture reply" : "", "journal returns expired reply");
    } finally {
      await manager.stop();
    }
  });
  await check("Concurrent duplicate requests run once", 200, gen.int(1, 10), async (n) => {
    const { manager, input } = jobs();
    try {
      let calls = 0;
      const identical = () =>
        manager.admit({
          ...input,
          run: async () => {
            calls++;
            return { result: { text: "done" } };
          },
        });
      const records = await Promise.all(Array.from({ length: n }, identical));
      assert.equal(new Set(records.map((x) => x.job_id)).size, 1);
      assert.equal(records.filter((r) => !r.duplicate).length, 1);
      for (const r of records) manager.start("a", r.job_id);
      await manager.wait("a", records[0].job_id);
      assert.equal(calls, 1);
    } finally {
      await manager.stop();
    }
  });
  const ttsRevision = (voice, scope) => {
    const tts = { provider: "openai", providers: { openai: { voice } } };
    const cfg = scope === "agent" ? { agents: { entries: { a: { tts } } } } : { tts };
    return resolveProfile({ agentId: "a" }, { agentIds: ["a"], cfg }).revision;
  };
  const voices = gen.record({
    a: gen.constantFrom("alloy", "nova", "echo"),
    b: gen.constantFrom("alloy", "nova", "echo"),
  });
  for (const scope of ["agent", "global"]) {
    await check("G5 " + scope + " voice changes invalidate the revision", 90, voices, ({ a, b }) => {
      assert.equal(
        ttsRevision(a, scope) === ttsRevision(b, scope),
        a === b,
        "voice and revision changes disagree",
      );
    });
  }
  function puck({ state = "ready", grant = true, failPost = false } = {}) {
    const calls = [];
    const cfg = {
      url: "https://fixture.invalid",
      media: "media_player.s",
      mic: "switch.s",
      tts: "tts.s",
      token: "synthetic",
    };
    const adapter = new PuckAdapter(cfg, {
      now: () => 0,
      fetchImpl: async (url, init) => {
        const path = new URL(url).pathname;
        if (init.method === "POST") {
          calls.push({ path, body: JSON.parse(init.body) });
          if (failPost) throw Error("simulated loss");
          return { ok: true, json: async () => [] };
        }
        const id = path.split("/").at(-1);
        const current = id === cfg.tts ? state : id === cfg.mic ? "off" : grant ? "idle" : "unavailable";
        return {
          ok: true,
          json: async () => ({ entity_id: id, state: current, attributes: { volume_level: 0.6 } }),
        };
      },
    });
    adapter.start();
    const run = (type, input, abort) =>
      adapter.invoke("sovereign.puck." + type, input, abort).catch((e) => ({ error: e.message }));
    return { calls, adapter, run, cfg };
  }
  await check(
    "V1 an unused available HA voice accepts its first announcement",
    100,
    gen.constantFrom("2026-12-12T00:00:00+00:00", "unknown", "unavailable"),
    async (state) => {
      const f = puck({ state });
      try {
        const outcome = await f.run("announce", { text: "fixture" });
        assert.equal(
          f.calls.length,
          state === "unavailable" ? 0 : 1,
          "available TTS rejected prior to first use",
        );
        if (f.calls.length) assert.equal(outcome.audio_heard, "unverified");
      } finally {
        await f.adapter.stop();
      }
    },
  );
  await check(
    "Puck volume writes use one fixed target within the allowed interval",
    1000,
    gen.record({
      hundredths: gen.int(0, 100),
      grant: gen.bool(),
      abort: gen.bool(),
      failPost: gen.bool(),
    }),
    async (v) => {
      const f = puck(v);
      try {
        const level = v.hundredths / 100;
        const result = await f.run("volume", { level }, v.abort ? AbortSignal.abort() : undefined);
        const valid = v.grant && !v.abort && level >= 0.5 && level <= 0.8;
        assert.equal(f.calls.length, valid ? 1 : 0);
        if (valid) {
          assert.deepEqual(f.calls[0], {
            path: "/api/services/media_player/volume_set",
            body: { entity_id: f.cfg.media, volume_level: level },
          });
          if (!v.failPost)
            assert.equal(
              result.outcome,
              level === 0.6 ? "ha_state_confirmed" : "ha_service_accepted_unconfirmed",
            );
        }
        if (!valid || v.failPost) assert.ok(result.error);
      } finally {
        await f.adapter.stop();
      }
    },
  );
  await check(
    "V11 announcement size counts Unicode scalar values",
    400,
    gen.record({ ascii: gen.int(0, 280), nonBmp: gen.int(0, 280) }),
    async (v) => {
      const f = puck();
      try {
        const msg = "a".repeat(v.ascii) + "🚲".repeat(v.nonBmp);
        const points = Array.from(msg).length;
        await f.run("announce", { text: msg });
        assert.equal(
          f.calls.length,
          points > 0 && points <= 280 ? 1 : 0,
          "character boundary differs from Unicode scalar count",
        );
      } finally {
        await f.adapter.stop();
      }
    },
  );
  for (const name of ["standalone", "hybrid"]) {
    await check(
      "V5 " + name + " checks the configured port range",
      500,
      gen.int(0, 70000),
      async (port) => {
        const answer = await node({ url: "wss://gateway.invalid:" + port + "/" });
        assert.equal(
          answer[name],
          port >= 1 && port <= 65535,
          "accepted an invalid port or refused a valid one",
        );
      },
    );
  }
}
try {
  await main();
} finally {
  for (const { proc } of children) proc.stdin.end();
  for (const { result } of children) assert.equal(await result, 0);
}
if (results.some((r) => r.outcome === "failed")) process.exitCode = 1;
