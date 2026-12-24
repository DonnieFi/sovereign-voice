const PREFIX = 'sovereign.puck';
export const COMMANDS = Object.freeze(['status', 'announce', 'volume', 'mute'].map(x => `${PREFIX}.${x}`));
const entity = (value, domain) => typeof value === 'string' && new RegExp(`^${domain}\\.[a-z0-9_]+$`).test(value);
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
function fail(code) { throw new Error(code); }

export function configFromEnv(env) {
  let url;
  try { url = new URL(env.PUCK_HA_URL); } catch { fail('INVALID_HA_URL'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
      url.search || url.hash || url.pathname !== '/') fail('INVALID_HA_URL');
  // Cleartext is intentionally loopback-only. Use a verified HTTPS ingress remotely.
  if (url.protocol === 'http:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) fail('HA_TLS_REQUIRED');
  if (!env.PUCK_HA_TOKEN || /[\r\n]/.test(env.PUCK_HA_TOKEN)) fail('MISSING_HA_TOKEN');
  if (!entity(env.PUCK_MEDIA_PLAYER, 'media_player') || !entity(env.PUCK_MIC_MUTE, 'switch') ||
      !entity(env.PUCK_TTS, 'tts')) fail('INVALID_HA_ENTITIES');
  return { url: url.origin, token: env.PUCK_HA_TOKEN, media: env.PUCK_MEDIA_PLAYER,
    mic: env.PUCK_MIC_MUTE, tts: env.PUCK_TTS };
}

export class PuckAdapter {
  constructor(config, { fetchImpl = globalThis.fetch, now = Date.now } = {}) {
    this.config = config; this.fetch = fetchImpl; this.now = now;
    this.started = false; this.active = null; this.draining = null;
  }
  start() { this.started = true; }
  disconnect() {
    if (this.draining) return this.draining;
    const active = this.active;
    this.draining = (active?.settled ?? Promise.resolve()).finally(() => { this.draining = null; });
    active?.controller.abort();
    return this.draining;
  }
  stop() { this.started = false; return this.disconnect(); }
  async request(path, body, signal) {
    signal.throwIfAborted();
    let response;
    try {
      response = await this.fetch(`${this.config.url}/api/${path}`, {
        method: body === undefined ? 'GET' : 'POST', redirect: 'error', signal,
        headers: { Authorization: `Bearer ${this.config.token}`, 'Content-Type': 'application/json' },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      if (!response.ok) fail('HA_REQUEST_FAILED');
      return await response.json();
    } catch { fail('HA_REQUEST_FAILED_OR_CANCELED'); } // Never echo URLs, token or HA response text.
  }
  async state(id, signal) {
    const result = await this.request(`states/${id}`, undefined, signal);
    if (!object(result) || result.entity_id !== id || typeof result.state !== 'string' ||
        !result.state || result.state === 'unavailable' || !object(result.attributes) ||
        // TTS state is a last-use timestamp. A new available entity has none.
        (result.state === 'unknown' && id !== this.config.tts)) fail('HA_STATE_UNAVAILABLE');
    return result;
  }
  async snapshot(signal) {
    // Drain both reads even if one rejects so disconnect remains a real barrier.
    const results = await Promise.allSettled([this.config.media, this.config.mic].map(id => this.state(id, signal)));
    const failure = results.find(result => result.status === 'rejected');
    if (failure) throw failure.reason;
    const [media, mic] = results.map(result => result.value);
    if (!['on', 'off'].includes(mic.state)) fail('HA_STATE_UNAVAILABLE');
    const volume = media.attributes.volume_level;
    if (typeof volume !== 'number' || !Number.isFinite(volume) || volume < 0 || volume > 1) fail('HA_STATE_UNAVAILABLE');
    return { schema_version: 1, backend: 'home_assistant', observed_at: new Date(this.now()).toISOString(),
      media: { entity_id: media.entity_id, state: media.state, volume,
        source_updated_at: media.last_updated ?? null },
      microphone: { entity_id: mic.entity_id, muted: mic.state === 'on',
        source_updated_at: mic.last_updated ?? null },
      hardware_freshness: 'unverified', audio_heard: 'unverified' };
  }
  async invoke(command, params = {}, externalSignal) {
    if (!this.started) fail('ADAPTER_STOPPED');
    if (this.draining) fail('ADAPTER_DRAINING');
    if (!COMMANDS.includes(command)) fail('UNSUPPORTED_COMMAND');
    if (!object(params)) fail('INVALID_PARAMS');
    const kind = command.slice(PREFIX.length + 1);
    const key = { status: null, announce: 'text', volume: 'level', mute: 'muted' }[kind];
    if (Object.keys(params).some(x => x !== key)) fail('INVALID_PARAMS');
    if (kind === 'announce' && (typeof params.text !== 'string' || !params.text.trim() ||
        params.text.length > 560 || !params.text.isWellFormed() || Array.from(params.text).length > 280 ||
        /[\x00-\x1f\x7f]/.test(params.text))) fail('INVALID_TEXT');
    // Match the existing firmware's safe amplifier range. Never silently clamp.
    if (kind === 'volume' && (typeof params.level !== 'number' || !Number.isFinite(params.level) ||
        params.level < 0.5 || params.level > 0.8)) fail('INVALID_VOLUME');
    if (kind === 'mute' && typeof params.muted !== 'boolean') fail('INVALID_MUTE');
    if (this.active) fail('ADAPTER_BUSY');
    const controller = new AbortController();
    const { promise: settled, resolve } = Promise.withResolvers();
    this.active = { controller, settled };
    const cancel = () => controller.abort();
    externalSignal?.addEventListener('abort', cancel, { once: true });
    if (externalSignal?.aborted) cancel();
    const timer = setTimeout(cancel, 5000);
    const signal = controller.signal;
    try {
      const before = await this.snapshot(signal); // Unavailable backend never authorizes a write.
      signal.throwIfAborted();
      if (kind === 'status') return before;
      let path, body;
      if (kind === 'announce') {
        await this.state(this.config.tts, signal);
        path = 'services/tts/speak';
        body = { entity_id: this.config.tts, media_player_entity_id: this.config.media, message: params.text, cache: false };
      } else if (kind === 'volume') {
        path = 'services/media_player/volume_set';
        body = { entity_id: this.config.media, volume_level: params.level };
      } else {
        path = `services/switch/turn_${params.muted ? 'on' : 'off'}`;
        body = { entity_id: this.config.mic };
      }
      await this.request(path, body, signal); // Single attempt: never retry ambiguous side effects.
      signal.throwIfAborted();
      if (kind === 'announce') return { schema_version: 1, outcome: 'ha_service_accepted', audio_heard: 'unverified' };
      const after = await this.snapshot(signal);
      const confirmed = kind === 'volume' ? Math.abs(after.media.volume - params.level) < 0.001 : after.microphone.muted === params.muted;
      return { schema_version: 1, outcome: confirmed ? 'ha_state_confirmed' : 'ha_service_accepted_unconfirmed', status: after };
    } finally {
      clearTimeout(timer); externalSignal?.removeEventListener('abort', cancel);
      this.active = null; resolve();
    }
  }
}

// Public node-host SDK contract: native host owns signed identity, pairing,
// reconnect and command admission. No private Gateway implementation imports.
export function createPuckCommands(options = {}) {
  let adapter;
  const prepare = async ({ env }) => { await adapter?.stop(); adapter = new PuckAdapter(configFromEnv(env), options); adapter.start(); };
  const onDisconnect = () => adapter?.disconnect();
  const watchAvailability = () => () => adapter?.stop();
  return COMMANDS.map(command => ({
    command, cap: 'sovereign-puck-ha', prepare, onDisconnect, watchAvailability,
    hasActiveWork: () => Boolean(adapter?.active || adapter?.draining),
    async handle(paramsJSON, io, context) {
      if (!adapter) fail('ADAPTER_NOT_PREPARED');
      let params;
      try { params = paramsJSON == null ? {} : JSON.parse(paramsJSON); } catch { fail('INVALID_PARAMS'); }
      return JSON.stringify(await adapter.invoke(command, params, io?.signal ?? context?.signal));
    },
  }));
}
