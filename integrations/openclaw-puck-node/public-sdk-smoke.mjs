// Resolve only public package exports from an operator-selected existing install.
// No install, config, device identity, sockets or private dist imports.
import assert from 'node:assert/strict';
import { createRequire, registerHooks } from 'node:module';
import { resolve } from 'node:path';
if (!process.env.OPENCLAW_SDK_ROOT) throw new Error('Set OPENCLAW_SDK_ROOT to the serving OpenClaw package root');
const hostRequire = createRequire(resolve(process.env.OPENCLAW_SDK_ROOT, 'package.json'));
const entryExport = hostRequire.resolve('openclaw/plugin-sdk/plugin-entry');
const hook = registerHooks({
  resolve(specifier, context, nextResolve) {
    return nextResolve(specifier === 'openclaw/plugin-sdk/plugin-entry' ? entryExport : specifier, context);
  },
});
try {
  const { default: entry } = await import('./index.mjs');
  const commands = [];
  entry.register({ registerNodeHostCommand(command) { commands.push(command); } });
  assert.equal(entry.id, 'openclaw-puck-node');
  assert.deepEqual(commands.map(c => c.command), [
    'sovereign.puck.status', 'sovereign.puck.announce', 'sovereign.puck.volume', 'sovereign.puck.mute',
  ]);
  assert.ok(commands.every(c => typeof c.handle === 'function' && !c.agentTool));
  console.log('Serving public SDK + actual index.mjs registration: PASS (four inert commands)');
} finally { hook.deregister(); }
