# Speaker handoff contract — bounded groundwork (sv-se0)

This describes the v1 diagnostic webhook only. It remains unsuitable for
personalization. The optional [speaker reply extension](speaker-replies.md)
uses a separate per-request Wyoming challenge on the original audio connection.

2026-12-07. Repository implementation only; **not deployed or certified in HA**.
This supersedes the older global “last accepted speaker” personalization advice
in the former `ha/README.md` for this package. Beads state remains owned by the parent task.

## Version and provenance

The vendored service remains package version `1.0.0`, based on
`VACInc/clawvoice` commit `947b802e6d95e8bcdd1b3e45f340cf19a44957cc` (MIT,
see `integrations/clawvoice-speaker-id/SOURCE.md` and `LICENSE`). This patch uses
existing repository code and original changes; no licensed-unknown adapter code
was copied. Wyoming stays at dependency version `1.10.0`. The webhook envelope
has its own integer `schema_version: 1`; neither a package nor protocol upgrade
is implied.

## Producer envelope

The detached `IdentityDispatcher.process` API is unchanged. It posts an additive
JSON envelope, for example (synthetic identity and times):

```json
{
  "schema_version": 1,
  "status": "accepted",
  "device_id": "sovereign-voice",
  "turn_id": "abcdef0123456789abcdef0123456789",
  "turn_id_scope": "tee-local",
  "source_ts": 1000.0,
  "ts": 1000.0,
  "user_id": "alice",
  "confidence": 0.93,
  "enforced": false
}
```

- `status`: `accepted`, `unknown`, or `uncertain`, from the primary classifier.
  Missing/unrecognized status becomes `unknown`; **confidence/name alone never
  imply acceptance**. Nonaccepted results replace any candidate ID with `unknown`.
  An accepted result with user ID `unknown` also becomes unknown.
- `device_id`: nonblank source device, at most 128 characters. The current proxy
  uses only the operator-configured device ID. This is attribution
  metadata, **not authenticated hardware identity**. A contradictory embedding
  response device is rejected; older responses may omit its device echo.
- `turn_id`: a fresh UUID4 hex string, 32 lowercase hex characters, created by the
  dispatcher for a valid source request. It stays unchanged on webhook retries.
  **It is not an HA Assist pipeline/conversation turn ID.** `turn_id_scope` makes
  this limitation explicit. UUIDs are not ordered; source time orders requests.
- `source_ts`: finite positive Unix seconds from the existing `utterance_ts`
  argument. In the current proxy this is tee wall-clock time at **audio-stop**,
  not microphone capture time, wake time, utterance start, or webhook receipt.
  Legacy `ts` is retained as an equal alias. Neither changes on retry.
- `user_id` must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`. `confidence` is a finite
  numeric cosine score in `[-1, 1]`, not a probability; booleans/strings are not
  numeric values for this contract. Invalid/missing user or confidence, a
  non-object response, and malformed `enforced` produce no stamp.
- Legacy `enforced` remains a strict boolean classifier-mode hint: true only for
  an accepted result, embedding `enforced: true`, and tee `SHADOW=0`. `SHADOW=1`
  always forces false. **Neither value grants authorization.** Secondary model
  candidates/scores do not promote identity or enter this envelope.

Backward compatibility is structural: existing fields and process call signature
remain. Legacy embedding responses without status now intentionally fail neutral;
legacy webhook consumers that ignore added fields still parse the envelope.
Consumers that require the old global name behavior are deliberately not given
that unsafe behavior. New HA receiver validation rejects unversioned envelopes.

## Bounded freshness and ordering

The v1 source lifetime is **5 seconds**, inclusive, with no future-clock tolerance.
This is a conservative output lifetime, not an inference or response-latency SLA.
The existing embedding timeout may exceed it; a late result is simply discarded.

Before audio conversion/identification, the dispatcher rejects missing, malformed,
stale, or future source metadata. It records a per-device source-time high-water
mark **before the first await**. Equal/older source requests are rejected; a newer
request invalidates earlier in-flight work even if its own identification fails.
Freshness is rechecked before embedding and each webhook attempt, using source
wall time plus a monotonic deadline that a wall-clock rollback cannot extend.
Retries retain the original ID/time and stop when expired or superseded.

Tracking is process-local, expires with the source lifetime, and is capped at 256
active device entries. At capacity, a new device is dropped rather than evicting a
live high-water mark. Equal timestamps may drop a legitimate turn; neutral is the
safe tie-breaker. Restart is **not** durable producer replay protection. This is
not a cryptographic replay protocol and cannot detect a replay that is deliberately
repackaged with fresh metadata by a trusted sender.

An HTTP request already in flight can still arrive late/out of order. Receiver
checks are mandatory; an HTTP 2xx alone does not establish accepted correlation.
A newer turn unknown to the receiver cannot be inferred from “latest stamp.”

## HA example: diagnostic only, never per-turn personalization

`ha/packages/sovereign_speaker_id.yaml` retains the legacy presentation entity
names, but `sensor.sovereign_speaker_status` is always `unknown` and the speaker
name sensor/helper is always `Unknown` under this package. Legacy composite
helper format remains `unknown|unknown|Unknown|source_ts`. Its source timestamp
is no longer overwritten by receipt time. Initial values prevent restoration of
a legacy cached name when this package is loaded.

Separate **historical diagnostic** helpers preserve device, tee-local turn ID,
source timestamp, and classifier status. They store no accepted user ID/name.
The diagnostic sensor evaluates source freshness when rendered; HA templates
using `now()` normally refresh each minute, so this diagnostic sensor is **not a
5-second identity-expiry mechanism** and must never feed personalization.

The local POST webhook accepts only the v1 shape, valid status/identity/score
fields, equal timestamp aliases, UUID-shaped tee-local ID, and age in `[0, 5]`.
The example pins `expected_device_id: sovereign-voice` to match the repository's
HA environment example. Other devices are dropped; change that literal only
when intentionally configuring an instance. This is a **single-device diagnostic
package**, not a multi-device global-speaker cache.

The freshness/high-water condition executes **inside the queued action**, so a
queued replay sees its predecessor's writes. Equal/older source timestamps and
repeated latest turn ID are dropped; queue delay is included in the age check.
The source high-water helper is written first and is not unconditionally reset
at startup. HA state restoration is not an authenticated durable replay ledger.
Malformed/missing/delayed/replayed results cannot set a name; absent results also
remain neutral. Shadow and nonshadow classifier results are equally uncorrelated.

The deployed MQTT automation is different and was not inspected or modified by
this work. Do not assume this package is active production configuration. Audit
all other writers/readers of these helpers before any adoption; an external
legacy automation could still overwrite helpers. The old README's prompt that
reads a global speaker name is not safe per-turn integration guidance.

## Blockers to real turn-scoped presentation

**Safe HA turn correlation remains unimplemented.** The current relay never
passes an Assist turn ID into `IdentityDispatcher`, and the generated local UUID
is not returned to the HA pipeline or its conversation handler. Even a recent,
correct-device accepted stamp can belong to an earlier utterance. Waiting briefly
for dispatch or inspecting a global helper cannot prove the match.

Required follow-on owners: Wyoming/protocol and HA conversation integration.
Resume only when they can provide a trusted, shared per-request identifier and
validate exact device + active turn + source time + response deadline, with a
bounded per-turn store, cancellation/supersession, consume-once/replay handling,
and neutral fallback for absent/late/unknown results. Shared ID transport and its
HA availability must be demonstrated, not assumed. A future correlated envelope
needs an explicit new scope/version and receiver, rather than relabeling the
current `tee-local` UUID as an Assist ID. Voice labels remain presentation only:
never inherit authenticated webchat privileges, private history, or tool access.

At-wake personalization/preroll, independent held-out speaker accuracy, physical
latency, deployment/MQTT verification, and HA runtime configuration validation
remain out of scope. No live configuration, service deployment/restart, voice
capture, enrollment, or private audio/model access was performed here.

## Verification

Synthetic PCM, fake HTTP sessions, and actual repository YAML/Jinja templates
exercise accepted/unknown/uncertain/missing status, malformed results and source
metadata, late inference, monotonic expiry, retry expiry/supersession, replay,
out-of-order and overlapping results, device isolation/capacity, receiver shape,
source-time preservation, neutral presentation, and a producer-to-package example.
Existing byte-exact Wyoming relay and detached webhook-retry tests still pass.
The relay forwards both directions independently of classifier completion. The configured task limit applies to the whole listener. At capacity the tee drops diagnostics and continues forwarding audio. The embedding timeout and webhook retries respect the original source lifetime.

Run the [speaker suite](../integrations/clawvoice-speaker-id/README.md#tests) for synthetic tests. Its Jinja harness exercises the example templates without loading HA. See [physical acceptance](performance.md) for on-device verification.
