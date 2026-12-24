import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { EXPECTED_FILES, validatePackage } from './scripts/check-package.mjs';
const root = fileURLToPath(new URL('.', import.meta.url));
const files = EXPECTED_FILES.map(path => ({ path }));

test('reviewed distributable is self-contained, attributed and version matched', () => {
  assert.deepEqual(validatePackage(root, files), { result: 'PASS', version: '0.1.0',
    files: 8, readiness: 'source-preview-only', registry_published: false });
});
for (const path of ['.env', 'models/voice.gguf', 'node_modules/anything', '../../secrets', 'family.wav']) {
  test(`unreviewed archive member is rejected: ${path}`, () => {
    assert.throws(() => validatePackage(root, [...files, { path }]), /reviewed public files/);
  });
}
test('missing entrypoint fails release validation', () => {
  assert.throws(() => validatePackage(root, files.filter(file => file.path !== 'index.mjs')), /reviewed public files/);
});
