// Offline release-candidate inspection. Does not install, publish or run lifecycle scripts.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync, lstatSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const EXPECTED_FILES = Object.freeze([
  'CHANGELOG.md', 'LICENSE', 'README.md', 'SECURITY.md', 'adapter.mjs',
  'index.mjs', 'openclaw.plugin.json', 'package.json',
].sort());

export function validatePackage(root, entries) {
  const actual = entries.map(entry => entry.path).sort();
  assert.deepEqual(actual, [...EXPECTED_FILES], 'Archive must contain exactly the reviewed public files');
  const json = name => JSON.parse(readFileSync(resolve(root, name), 'utf8'));
  const pkg = json('package.json'), manifest = json('openclaw.plugin.json');
  assert.equal(pkg.name, manifest.id);
  assert.equal(pkg.version, manifest.version);
  assert.equal(pkg.license, 'MIT');
  assert.deepEqual(pkg.openclaw.extensions, ['./index.mjs']);
  assert.equal(pkg.peerDependencies.openclaw, '2026.12.6-beta.1');
  assert.deepEqual(pkg.openclaw.build, { openclawVersion: '2026.12.6-beta.1', pluginSdkVersion: '2026.12.6-beta.1' });
  assert.equal(manifest.configSchema.additionalProperties, false);
  assert.deepEqual(manifest.configSchema.properties, {});
  assert.equal(pkg.scripts?.preinstall, undefined);
  assert.equal(pkg.scripts?.install, undefined);
  assert.equal(pkg.scripts?.postinstall, undefined);
  for (const name of actual) {
    assert.ok(lstatSync(resolve(root, name)).isFile(), `No symlink/nonfile: ${name}`);
    const text = readFileSync(resolve(root, name), 'utf8');
    assert.ok(!/openclaw\/dist\/|\.\.\/\.\.\//.test(text), `No private/external imports: ${name}`);
    assert.ok(!/\/(?:home|mnt)\/(?:red|adata)\//.test(text), `No workstation paths: ${name}`);
    assert.ok(!/https?:\/\/[^\s"'<>]*\.lan\b/.test(text), `No private hostname: ${name}`);
    assert.ok(!/\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3})\b/.test(text), `No LAN address: ${name}`);
    assert.ok(!/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}\b/.test(text), `No private key/token: ${name}`);
  }
  return { result: 'PASS', version: pkg.version, files: actual.length,
    readiness: 'source-preview-only', registry_published: false };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
  const packed = JSON.parse(execFileSync('npm', ['pack', '--dry-run', '--json', '--ignore-scripts', '--offline'],
    { cwd: root, timeout: 20000, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }));
  assert.equal(packed.length, 1);
  console.log(JSON.stringify(validatePackage(root, packed[0].files)));
}
