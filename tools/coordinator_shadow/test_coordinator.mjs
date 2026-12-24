// Fault-injection tests for the PoC3 coordinator shadow (Issue #141).
// Run: node tools/coordinator_shadow/test_coordinator.mjs
// Exit code 0 = all pass. No network, no deploy, no secrets.
import assert from "node:assert/strict";
import { CoordinatorCore, MemoryStorage, MAX_PING_DECISIONS } from "./coordinator.mjs";

let passed = 0;
function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`ok - ${name}`);
  } catch (err) {
    console.error(`FAIL - ${name}\n${err.stack}`);
    process.exitCode = 1;
  }
}

function harness(start = 1_000_000) {
  let t = start;
  const storage = new MemoryStorage();
  const core = new CoordinatorCore(storage, { now: () => t });
  return { core, storage, advance: (ms) => { t += ms; }, now: () => t };
}
const A = { event_id: "evt-1", work_key: "platform:poc3:shadow:v1" };

test("parallel claim: exactly one lease wins", () => {
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  // Interleaved claim attempts as parallel runs would issue them; the
  // core's synchronous critical section serializes them (DO semantics).
  const results = ["run-a", "run-b", "run-c"].map((actor) =>
    core.claim({ ...A, actor }));
  assert.equal(results.filter((r) => r.ok).length, 1);
  assert.equal(results.filter((r) => r.reason === "lease-held").length, 2);
  assert.equal(core.get(A).record.lease_owner, "run-a");
});

test("duplicate ACK is idempotent: same fence, no state change", () => {
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  const first = core.claim({ ...A, actor: "run-a" });
  const again = core.claim({ ...A, actor: "run-a" });
  assert.equal(first.ok, true);
  assert.equal(again.ok, true);
  assert.equal(again.duplicate, true);
  assert.equal(again.fence, first.fence);
  assert.equal(core.get(A).record.history.filter((h) => h.state === "claimed").length, 1);
});

test("stale fence is rejected and mutates nothing", () => {
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  const { fence } = core.claim({ ...A, actor: "run-a" });
  const stale = core.transition({ ...A, actor: "run-a", fence: fence - 1, to: "done" });
  assert.equal(stale.ok, false);
  assert.equal(stale.reason, "stale-fence");
  const wrongActor = core.transition({ ...A, actor: "run-b", fence, to: "done" });
  assert.equal(wrongActor.ok, false);
  assert.equal(core.get(A).record.state, "claimed");
  const good = core.transition({ ...A, actor: "run-a", fence, to: "done" });
  assert.equal(good.ok, true);
  assert.equal(core.get(A).record.state, "done");
});

test("crash between reserve and complete: recovery rolls back, fence never reused", () => {
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  const crashed = core.claim({ ...A, actor: "run-a", reserveOnly: true });
  assert.equal(crashed.ok, false);
  assert.equal(core.get(A).record.lease_owner, null);
  const rec = core.recover(A);
  assert.equal(rec.recovered, true);
  assert.equal(rec.rolled_back_fence, crashed.fence);
  const next = core.claim({ ...A, actor: "run-b" });
  assert.equal(next.ok, true);
  assert.ok(next.fence > crashed.fence, "fence must be monotonic across rollback");
  // The crashed run's fence is stale against the new lease.
  const stale = core.transition({ ...A, actor: "run-a", fence: crashed.fence, to: "done" });
  assert.equal(stale.reason, "stale-fence");
});

test("alarm: ping cap then escalate; replay is idempotent", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  core.claim({ ...A, actor: "run-a" });
  assert.equal(core.alarm(A).decision, "none"); // not due yet
  for (let i = 1; i <= MAX_PING_DECISIONS; i += 1) {
    advance(61_000);
    const r = core.alarm(A);
    assert.equal(r.decision, "ping");
    assert.equal(r.n, i);
    // Replay of the same epoch (deadline unchanged until next due):
    assert.equal(core.alarm(A).decision, "none");
  }
  advance(61_000);
  const esc = core.alarm(A);
  assert.equal(esc.decision, "escalate");
  assert.equal(core.get(A).record.state, "escalated");
  assert.equal(core.alarm(A).decision, "none");
});

test("heartbeat re-arms alarm and resets the due epoch", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  const { fence } = core.claim({ ...A, actor: "run-a" });
  advance(61_000);
  assert.equal(core.alarm(A).decision, "ping");
  const hb = core.transition({ ...A, actor: "run-a", fence, to: "heartbeat" });
  assert.equal(hb.ok, true);
  assert.equal(core.alarm(A).decision, "none"); // fresh deadline not due
});

test("malformed state fails closed with GitHub STATUS fallback", () => {
  const { core, storage } = harness();
  storage.plantRaw(`${A.event_id}\n${A.work_key}`, { bogus: true });
  for (const r of [
    core.claim({ ...A, actor: "run-a" }),
    core.alarm(A),
    core.get(A),
  ]) {
    assert.equal(r.ok, false);
    assert.equal(r.reason, "malformed-state");
    assert.equal(r.fallback, "github-status");
  }
});

test("partial failure: storage put failure grants no lease, fallback reported", () => {
  const { core, storage } = harness();
  core.assign({ ...A, role: "platform" });
  storage.failNextPut = true; // reserve write fails
  const r = core.claim({ ...A, actor: "run-a" });
  assert.equal(r.ok, false);
  assert.equal(r.reason, "storage-failure");
  assert.equal(r.fallback, "github-status");
  assert.equal(core.get(A).record.lease_owner, null);
  // After the failure clears, a claim can still win exactly once.
  assert.equal(core.claim({ ...A, actor: "run-a" }).ok, true);
  assert.equal(core.claim({ ...A, actor: "run-b" }).ok, false);
});

test("segments: unknown endpoints stay unknown, known ones compute", () => {
  const { core } = harness(2_000_000);
  core.assign({ ...A, role: "platform", assigned_at: 1_900_000, wake_at: null });
  core.claim({ ...A, actor: "run-a" });
  const s = core.segments(A);
  assert.equal(s.assign_to_wake_ms, "unknown");
  assert.equal(s.wake_to_ack_ms, "unknown");
  assert.equal(s.assign_to_claim_ms, 100_000);
});

test("terminal states reject further claims and transitions", () => {
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  const { fence } = core.claim({ ...A, actor: "run-a" });
  core.transition({ ...A, actor: "run-a", fence, to: "blocked" });
  assert.equal(core.claim({ ...A, actor: "run-b" }).reason, "already-blocked");
  assert.equal(
    core.transition({ ...A, actor: "run-a", fence, to: "done" }).reason,
    "already-blocked");
});

test("assign is idempotent per event_id+work_key", () => {
  const { core } = harness();
  assert.equal(core.assign({ ...A, role: "platform" }).duplicate, false);
  assert.equal(core.assign({ ...A, role: "platform" }).duplicate, true);
});

console.log(`\n${passed} tests passed${process.exitCode ? " (with failures above)" : ""}`);
