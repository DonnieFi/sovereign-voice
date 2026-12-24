import { definePluginEntry } from 'openclaw/plugin-sdk/plugin-entry';
import { createPuckCommands } from './adapter.mjs';

// Registration is inert: configuration is read only during node-host preparation.
export default definePluginEntry({
  id: 'openclaw-puck-node',
  name: 'HA-backed puck node',
  description: 'Host-side HA proxy, not an ESP32 OpenClaw audio client.',
  register(api) {
    for (const command of createPuckCommands()) api.registerNodeHostCommand(command);
  },
});
