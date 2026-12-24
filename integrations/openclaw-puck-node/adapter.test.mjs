import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { PuckAdapter, COMMANDS, configFromEnv, createPuckCommands } from './adapter.mjs';

const env = { PUCK_HA_URL: 'http://127.0.0.1', PUCK_HA_TOKEN: 'synthetic-test-only',
  PUCK_MEDIA_PLAYER: 'media_player.synthetic', PUCK_MIC_MUTE: 'switch.synthetic_mic', PUCK_TTS: 'tts.synthetic' };
function fixture() {
  const writes = []; let volume = 0.6, mute = 'off';
  const states = { 'tts.synthetic': { state: 'ready', attributes: {} } };
  const fetchImpl = async (url, options) => {
    options.signal.throwIfAborted();
    const path = new URL(url).pathname;
    if (options.method === 'POST') {
      const body = JSON.parse(options.body); writes.push({ path, body });
      if (path.endsWith('/volume_set')) volume = body.volume_level;
      if (path.endsWith('/turn_on')) mute = 'on';
      if (path.endsWith('/turn_off')) mute = 'off';
      return { ok: true, json: async () => [] };
    }
    const id = path.slice('/api/states/'.length);
    const row = states[id] ?? (id.startsWith('media_player.') ? { state: 'idle', attributes: { volume_level: volume } } : { state: mute, attributes: {} });
    return { ok: true, json: async () => ({ entity_id: id, last_updated: '2026-01-01T00:00:00Z', ...row }) };
  };
  const adapter = new PuckAdapter(configFromEnv(env), { fetchImpl }); adapter.start();
  return { adapter, writes, states, fetchImpl };
}

test('HA status labels observation, not hardware freshness or audible proof', async () => {
  const { adapter, writes } = fixture(); const result = await adapter.invoke(COMMANDS[0]);
  assert.equal(result.hardware_freshness, 'unverified');
  assert.equal(result.audio_heard, 'unverified');
  assert.equal(result.media.source_updated_at, '2026-01-01T00:00:00Z');
  assert.equal(result.microphone.muted, false); assert.equal(writes.length, 0);
});
test('volume uses fixed target and verifies HA state', async () => {
  const { adapter, writes } = fixture(); const result = await adapter.invoke(COMMANDS[2], { level: 0.7 });
  assert.equal(result.outcome, 'ha_state_confirmed');
  assert.deepEqual(writes, [{ path: '/api/services/media_player/volume_set', body: { entity_id: env.PUCK_MEDIA_PLAYER, volume_level: 0.7 } }]);
});
test('mute refers only to microphone switch, and verifies HA state', async () => {
  const { adapter, writes } = fixture(); const result = await adapter.invoke(COMMANDS[3], { muted: true });
  assert.equal(result.status.microphone.muted, true); assert.equal(result.outcome, 'ha_state_confirmed');
  assert.equal(writes[0].path, '/api/services/switch/turn_on');
});
test('announcement means HA service accepted, never heard/completed', async () => {
  const { adapter, writes, states } = fixture();
  states['tts.synthetic'].state = 'unknown'; // Initial timestamp before first use.
  const result = await adapter.invoke(COMMANDS[1], { text: '🎵'.repeat(280) });
  await assert.rejects(adapter.invoke(COMMANDS[1], { text: '🎵'.repeat(281) }));
  await assert.rejects(adapter.invoke(COMMANDS[1], { text: 'broken\ud800' }));
  states['tts.synthetic'].state = 'unavailable';
  await assert.rejects(adapter.invoke(COMMANDS[1], { text: 'Unavailable' }));
  states['tts.synthetic'].state = 'ready';
  states['media_player.synthetic'] = { state: 'unknown', attributes: { volume_level: 0.6 } };
  await assert.rejects(adapter.invoke(COMMANDS[1], { text: 'Unknown player' }));
  assert.equal(writes.length, 1);
  assert.deepEqual(result, { schema_version: 1, outcome: 'ha_service_accepted', audio_heard: 'unverified' });
  assert.equal(writes[0].path, '/api/services/tts/speak'); assert.equal(writes[0].body.cache, false);
});
for (const [command, params] of [
  ['system.run', {}], [COMMANDS[0], { entity_id: 'switch.other' }], [COMMANDS[0], []],
  [COMMANDS[2], { level: 1 }], [COMMANDS[2], { level: '0.6' }], [COMMANDS[2], { level: NaN }],
  [COMMANDS[3], { muted: 'true' }], [COMMANDS[1], { text: 'x'.repeat(281) }],
  [COMMANDS[1], { text: '' }], [COMMANDS[1], { text: 'bad\ntext' }],
]) test(`reject invalid ${command} ${JSON.stringify(params)}`, async () => {
  const { adapter, writes } = fixture(); await assert.rejects(adapter.invoke(command, params)); assert.equal(writes.length, 0);
});
test('unavailable and malformed HA state fail closed before effects', async () => {
  for (const bad of [{ state: 'unavailable', attributes: {} }, { state: 'idle', attributes: { volume_level: '0.6' } }, { entity_id: 'media_player.other', state: 'idle', attributes: { volume_level: 0.6 } }]) {
    const { adapter, states, writes } = fixture(); states[env.PUCK_MEDIA_PLAYER] = bad;
    await assert.rejects(adapter.invoke(COMMANDS[1], { text: 'Test' }), /HA_STATE_UNAVAILABLE/); assert.equal(writes.length, 0);
  }
});
test('two independent reads each fail once and hide backend contents', async () => {
  let calls = 0;
  const adapter = new PuckAdapter(configFromEnv(env), { fetchImpl: async () => { calls++; throw new Error('sensitive backend contents'); } });
  adapter.start(); await assert.rejects(adapter.invoke(COMMANDS[0]), /^Error: HA_REQUEST_FAILED_OR_CANCELED$/); assert.equal(calls, 2);
});
test('stopped, pre-canceled and disconnected lifetimes do not perform writes', async () => {
  const { adapter, writes } = fixture(); await adapter.stop(); await assert.rejects(adapter.invoke(COMMANDS[0]), /STOPPED/);
  adapter.start(); const controller = new AbortController(); controller.abort();
  await assert.rejects(adapter.invoke(COMMANDS[1], { text: 'Test' }, controller.signal)); assert.equal(writes.length, 0);
});
test('disconnect aborts in-flight HA work; fresh calls are possible on reconnect', async () => {
  const original = fixture(); let entered;
  const waiting = new Promise(resolve => { entered = resolve; });
  original.adapter.fetch = (_url, { signal }) => new Promise((_resolve, reject) => {
    entered(); signal.addEventListener('abort', () => reject(new Error('aborted')), { once: true });
  });
  const pending = original.adapter.invoke(COMMANDS[0]); await waiting;
  await assert.rejects(original.adapter.invoke(COMMANDS[0]), /BUSY/);
  const rejected = assert.rejects(pending, /CANCELED/);
  await original.adapter.disconnect(); await rejected;
  original.adapter.fetch = original.fetchImpl;
  assert.equal((await original.adapter.invoke(COMMANDS[0])).schema_version, 1);
});
test('public node-host descriptors: explicit prepare, cancellation, teardown', async () => {
  const { fetchImpl } = fixture(); const commands = createPuckCommands({ fetchImpl });
  assert.deepEqual(commands.map(x => x.command), COMMANDS);
  assert.ok(commands.every(x => !x.agentTool && !x.computerUse));
  await assert.rejects(commands[0].handle('{}'), /NOT_PREPARED/);
  await commands[0].prepare({ env });
  assert.equal(JSON.parse(await commands[0].handle('{}')).backend, 'home_assistant');
  await assert.rejects(commands[0].handle('{'), /INVALID_PARAMS/);
  await commands[0].onDisconnect(); // No automatic command replay.
  const cleanup = commands[0].watchAvailability(); await cleanup();
  await assert.rejects(commands[0].handle('{}'), /STOPPED/);
});
test('untrusted endpoints and malformed entities are rejected without I/O', () => {
  for (const patch of [{ PUCK_HA_URL: 'http://192.168.1.1' }, { PUCK_HA_URL: 'https://user:pass@example.com' },
    { PUCK_HA_URL: 'https://example.com/path' }, { PUCK_HA_TOKEN: '' }, { PUCK_MIC_MUTE: 'script.anything' }]) {
    assert.throws(() => configFromEnv({ ...env, ...patch }));
  }
});
test('actual HTTP transport against loopback fake HA', async () => {
  const observed = [];
  const server = http.createServer((req, res) => {
    observed.push({ path: req.url, auth: req.headers.authorization });
    const id = req.url.slice('/api/states/'.length);
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ entity_id: id, state: id.startsWith('switch.') ? 'off' : 'idle', attributes: { volume_level: 0.6 } }));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    const adapter = new PuckAdapter(configFromEnv({ ...env, PUCK_HA_URL: `http://127.0.0.1:${server.address().port}` }));
    adapter.start(); const result = await adapter.invoke(COMMANDS[0]); await adapter.stop();
    assert.equal(result.backend, 'home_assistant'); assert.equal(observed.length, 2);
    assert.ok(observed.every(x => x.auth === `Bearer ${env.PUCK_HA_TOKEN}`));
  } finally { await new Promise(resolve => server.close(resolve)); }
});

test('awaited descriptor disconnect drains native fetch before reconnect or teardown', async () => {
  let entered;
  const requested = new Promise(resolve => { entered = resolve; });
  const server = http.createServer((_req, _res) => { entered(); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const { fetchImpl } = fixture();
  let useNative = true;
  const commands = createPuckCommands({ fetchImpl: (...args) =>
    useNative ? fetch(...args) : fetchImpl(...args) });
  try {
    await commands[0].prepare({ env: { ...env, PUCK_HA_URL: `http://127.0.0.1:${server.address().port}` } });
    const request = commands[0].handle('{}');
    const rejection = assert.rejects(request, /CANCELED/);
    await requested;
    assert.equal(commands[0].hasActiveWork(), true);
    await commands[0].onDisconnect();
    assert.equal(commands[0].hasActiveWork(), false);
    useNative = false;
    assert.equal(JSON.parse(await commands[0].handle('{}')).backend, 'home_assistant');
    await rejection;
    await commands[0].watchAvailability()();
    await assert.rejects(commands[0].handle('{}'), /STOPPED/);
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
});

test('stop and repeated disconnect wait for retained cancellation cleanup', async () => {
  const { adapter } = fixture();
  let entered; const releases = [];
  const requested = new Promise(resolve => { entered = resolve; });
  adapter.fetch = (_url, { signal }) => new Promise((_resolve, reject) => {
    entered();
    signal.addEventListener('abort', () => { releases.push(() => reject(Error('aborted'))); }, { once: true });
  });
  const request = adapter.invoke(COMMANDS[0]);
  const rejection = assert.rejects(request, /CANCELED/);
  await requested;
  const first = adapter.disconnect(), again = adapter.disconnect();
  assert.equal(first, again);
  await assert.rejects(adapter.invoke(COMMANDS[0]), /DRAINING/);
  const stopped = adapter.stop();
  assert.ok(adapter.active);
  assert.equal(releases.length, 2);
  for (const release of releases) release();
  await stopped;
  assert.equal(adapter.active, null);
  await rejection;
  await assert.rejects(adapter.invoke(COMMANDS[0]), /STOPPED/);
});

test('independent reads overlap and a failed read still drains its sibling before further work', async () => {
  const { adapter } = fixture();
  const slow = Promise.withResolvers();
  let calls = 0;
  adapter.fetch = async () => {
    if (++calls === 1) throw Error('synthetic');
    await slow.promise;
    throw Error('synthetic');
  };
  const result = assert.rejects(adapter.invoke(COMMANDS[0]), /HA_REQUEST_FAILED/);
  assert.equal(calls, 2);
  await assert.rejects(adapter.invoke(COMMANDS[0]), /BUSY/);
  slow.resolve();
  await result;
  assert.equal(calls, 2);
});
