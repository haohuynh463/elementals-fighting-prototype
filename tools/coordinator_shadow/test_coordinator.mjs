// Fault-injection tests for the PoC3 coordinator shadow (Issue #141).
// Run: node tools/coordinator_shadow/test_coordinator.mjs
// Exit code 0 = all pass. No network, no deploy, no secrets.
import assert from "node:assert/strict";
import { CoordinatorCore, MemoryStorage, MAX_PING_DECISIONS, ESCALATE_AFTER_MS } from "./coordinator.mjs";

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
  // Ping cap reached at ~183s silence: no third ping, no early
  // escalate before >300s without real progress.
  const capped = core.alarm(A);
  assert.equal(capped.decision, "none");
  assert.equal(capped.reason, "ping-cap-wait-escalate");
  advance(ESCALATE_AFTER_MS);
  const esc = core.alarm(A);
  assert.equal(esc.decision, "escalate");
  assert.equal(esc.intent.channel, "muse-connection");
  assert.equal(esc.intent.dedupe_key, `${A.event_id}:escalate`);
  assert.equal(esc.intent.sent, false);
  assert.equal(core.get(A).record.state, "escalated");
  const replay = core.alarm(A);
  assert.equal(replay.decision, "none");
  assert.equal(replay.intent.dedupe_key, esc.intent.dedupe_key);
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


test("F1: invalid actor never gets a lease; exactly one valid lease after", () => {
  for (const actor of [null, undefined, "", "   ", 0, false, {}, []]) {
    const { core } = harness();
    core.assign({ ...A, role: "platform" });
    const bad = core.claim({ ...A, actor });
    assert.equal(bad.ok, false, `actor=${String(actor)}`);
    assert.equal(bad.reason, "invalid-argument");
    assert.equal(bad.fallback, "github-status");
    assert.equal(core.get(A).record.lease_owner, null);
    assert.equal(core.get(A).record.fence, 0);
    // The invalid attempt must not enable a second live lease.
    assert.equal(core.claim({ ...A, actor: "run-a" }).ok, true);
    assert.equal(core.claim({ ...A, actor: "run-b" }).reason, "lease-held");
    assert.equal(core.get(A).record.lease_owner, "run-a");
  }
  const { core } = harness();
  core.assign({ ...A, role: "platform" });
  for (const bad of [
    core.claim({ event_id: 123, work_key: A.work_key, actor: "run-a" }),
    core.claim({ event_id: A.event_id, work_key: null, actor: "run-a" }),
    core.claim({ ...A, actor: "run-a", reserveOnly: "yes" }),
    core.transition({ ...A, actor: null, fence: 1, to: "done" }),
    core.transition({ ...A, actor: "run-a", fence: "1", to: "done" }),
    core.transition({ ...A, actor: "run-a", fence: -1, to: "done" }),
    core.recover({ event_id: "", work_key: A.work_key }),
    core.alarm({ event_id: A.event_id, work_key: 42 }),
    core.segments({ event_id: null, work_key: A.work_key }),
    core.get({ event_id: A.event_id, work_key: "" }),
  ]) {
    assert.equal(bad.ok, false);
    assert.equal(bad.reason, "invalid-argument");
    assert.equal(bad.fallback, "github-status");
  }
  assert.equal(core.get(A).record.lease_owner, null);
});

test("F2: every malformed field fails closed, no throw, no mutation, no cross-key write", () => {
  const key = `${A.event_id}\n${A.work_key}`;
  const mutations = [
    (r) => { delete r.history; },
    (r) => { r.history = "x"; },
    (r) => { r.history = []; },
    (r) => { r.history = [{}]; },
    (r) => { r.history = [{ state: "claimed", at: "x" }]; },
    (r) => { r.reserve = "x"; },
    (r) => { r.reserve = { actor: "run-x" }; }, // missing fence
    (r) => { r.reserve = { actor: "run-x", fence: Number.NaN, at: 1 }; },
    (r) => { r.reserve = { actor: null, fence: 99, at: 1 }; },
    (r) => { r.event_id = "evt-other"; },
    (r) => { r.work_key = "other:key"; },
    (r) => { r.alarm_deadline = "soon"; },
    (r) => { r.alarm_deadline = null; }, // claimed without deadline
    (r) => { r.last_alarm_epoch = "x"; },
    (r) => { r.lease_owner = null; }, // claimed without owner (F1 shape)
    (r) => { r.lease_owner = 123; },
    (r) => { r.role = 123; },
    (r) => { r.assigned_at = "x"; },
    (r) => { r.wake_at = Number.NaN; },
    (r) => { r.claimed_at = null; },
    (r) => { r.fence = Number.NaN; },
    (r) => { r.fence = 0; }, // lease held with fence 0
    (r) => { r.ping_decisions = -1; },
    (r) => { r.ping_decisions = 1.5; },
    (r) => { r.state = "bogus"; },
  ];
  for (const mutate of mutations) {
    const { core, storage } = harness();
    core.assign({ ...A, role: "platform", assigned_at: 900_000, wake_at: 950_000 });
    const { fence } = core.claim({ ...A, actor: "run-a" });
    const raw = storage.get(key);
    mutate(raw);
    storage.plantRaw(key, raw);
    const snapshot = structuredClone(raw);
    const results = [
      core.claim({ ...A, actor: "run-b" }),
      core.transition({ ...A, actor: "run-a", fence, to: "heartbeat" }),
      core.alarm(A),
      core.recover(A),
      core.segments(A),
      core.get(A),
      core.assign({ ...A, role: "platform" }),
    ];
    for (const r of results) {
      assert.equal(r.ok, false);
      assert.equal(r.reason, "malformed-state");
      assert.equal(r.fallback, "github-status");
    }
    assert.deepEqual(storage.map.get(key), snapshot, "malformed record mutated");
    assert.equal(storage.map.size, 1, "write leaked to another key");
  }
});

test("F2: recover never writes a NaN fence from a malformed reserve", () => {
  const { core, storage } = harness();
  core.assign({ ...A, role: "platform" });
  const key = `${A.event_id}\n${A.work_key}`;
  const raw = storage.get(key);
  raw.reserve = { actor: "run-x", at: 1_000_000 }; // fence missing
  storage.plantRaw(key, raw);
  const r = core.recover(A);
  assert.equal(r.ok, false);
  assert.equal(r.reason, "malformed-state");
  assert.equal(storage.map.get(key).fence, 0);
});

test("F3: invalid assign creates nothing; segments never NaN/negative", () => {
  const badAssigns = [
    { event_id: 123, work_key: A.work_key, role: "platform" },
    { event_id: A.event_id, work_key: null, role: "platform" },
    { ...A, role: "" },
    { ...A, role: 123 },
    { ...A, role: null },
    { ...A, role: "platform", assigned_at: "x", wake_at: 5 },
    { ...A, role: "platform", assigned_at: Number.NaN },
    { ...A, role: "platform", wake_at: Number.POSITIVE_INFINITY },
    { ...A, role: "platform", assigned_at: -1 },
    { ...A, role: "platform", assigned_at: 100, wake_at: 50 },
  ];
  for (const args of badAssigns) {
    const { core, storage } = harness();
    const r = core.assign(args);
    assert.equal(r.ok, false);
    assert.equal(r.reason, "invalid-argument");
    assert.equal(r.fallback, "github-status");
    assert.equal(storage.map.size, 0, "invalid assign persisted a record");
  }
  // Clock-skewed reported assign time: segment is "unknown", not negative.
  const { core } = harness(2_000_000);
  core.assign({ ...A, role: "platform", assigned_at: 3_000_000, wake_at: 3_100_000 });
  core.claim({ ...A, actor: "run-a" });
  const s = core.segments(A);
  assert.equal(s.assign_to_wake_ms, 100_000);
  assert.equal(s.assign_to_claim_ms, "unknown");
  for (const v of [s.assign_to_wake_ms, s.wake_to_ack_ms, s.assign_to_claim_ms]) {
    assert.ok(v === "unknown" || (Number.isFinite(v) && v >= 0));
  }
});

test("assigned-stall: unclaimed assignment pings cap 2 then escalates", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  assert.equal(core.alarm(A).decision, "none"); // pickup deadline not due
  advance(61_000);
  const p1 = core.alarm(A);
  assert.equal(p1.decision, "ping");
  assert.equal(p1.n, 1);
  assert.equal(core.alarm(A).decision, "none"); // replay idempotent
  advance(61_000);
  assert.equal(core.alarm(A).n, 2);
  advance(61_000);
  assert.equal(core.alarm(A).decision, "none"); // cap, wait >300s
  advance(ESCALATE_AFTER_MS);
  assert.equal(core.alarm(A).decision, "escalate");
  assert.equal(core.get(A).record.state, "escalated");
  assert.equal(core.claim({ ...A, actor: "run-a" }).reason, "already-escalated");
  // Reported assign time already past the pickup deadline: due at once.
  const late = harness(2_000_000);
  late.core.assign({ ...A, role: "platform", assigned_at: 2_000_000 - 61_000 });
  assert.equal(late.core.alarm(A).decision, "ping");
  // Claiming before the deadline re-arms as a heartbeat deadline.
  const claimed = harness();
  claimed.core.assign({ ...A, role: "platform" });
  claimed.advance(30_000);
  claimed.core.claim({ ...A, actor: "run-a" });
  claimed.advance(31_000);
  assert.equal(claimed.core.alarm(A).decision, "none");
});

test("wiring: ping intents deduped by event+attempt, max 2, overhead measured", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  core.claim({ ...A, actor: "run-a" });
  advance(61_000);
  const p1 = core.alarm(A);
  assert.equal(p1.intent.dedupe_key, `${A.event_id}:ping:1`);
  assert.equal(p1.intent.channel, "worker-direct");
  assert.equal(p1.intent.shadow, true);
  assert.equal(p1.intent.sent, false);
  assert.ok(p1.overhead.latency_ms >= 0);
  assert.equal(p1.overhead.requests, 0);
  assert.ok(p1.overhead.token_proxy > 0);
  assert.equal(core.alarm(A).decision, "none"); // duplicate alarm
  advance(61_000);
  const p2 = core.alarm(A);
  assert.equal(p2.intent.dedupe_key, `${A.event_id}:ping:2`);
  advance(61_000);
  assert.equal(core.alarm(A).decision, "none"); // never a third ping
  assert.equal(core.get(A).record.ping_intents.length, 2);
});

test("wiring: real progress resets escalate clock; empty heartbeat does not", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  const { fence } = core.claim({ ...A, actor: "run-a" });
  advance(200_000);
  const empty = core.transition({ ...A, actor: "run-a", fence,
    to: "heartbeat", progress: false });
  assert.equal(empty.decision, "heartbeat-empty");
  advance(101_000); // 301s since claim, empty heartbeat must not reset
  assert.equal(core.alarm(A).decision, "escalate");
  // Real progress (changed hash) resets; unchanged hash does not.
  const h2 = harness();
  h2.core.assign({ ...A, role: "platform" });
  const f2 = h2.core.claim({ ...A, actor: "run-a" }).fence;
  h2.advance(200_000);
  const real = h2.core.transition({ ...A, actor: "run-a", fence: f2,
    to: "heartbeat", progress_hash: "head-1" });
  assert.equal(real.progress, true);
  h2.advance(200_000);
  const same = h2.core.transition({ ...A, actor: "run-a", fence: f2,
    to: "heartbeat", progress_hash: "head-1" });
  assert.equal(same.decision, "heartbeat-empty");
  h2.advance(101_000);
  assert.equal(h2.core.alarm(A).decision, "escalate");
});

test("wiring: stale fence cannot ping/escalate/resume/commit", () => {
  const { core, advance } = harness();
  core.assign({ ...A, role: "platform" });
  const { fence } = core.claim({ ...A, actor: "run-a" });
  advance(400_000);
  for (const r of [
    core.alarm({ ...A, actor: "run-b", fence }),
    core.resume({ ...A, actor: "run-b", fence }),
    core.resume({ ...A, actor: "run-a", fence: fence - 1 }),
    core.transition({ ...A, actor: "run-b", fence, to: "done" }),
  ]) {
    assert.equal(r.ok, false);
    assert.equal(r.reason, "stale-fence");
  }
  assert.equal(core.get(A).record.ping_intents.length, 0);
  assert.equal(core.get(A).record.escalate_intent, null);
  // Lease holder resume escalates exactly once; replay deduped.
  const esc = core.resume({ ...A, actor: "run-a", fence });
  assert.equal(esc.decision, "escalate");
  assert.equal(core.alarm(A).intent.dedupe_key, esc.intent.dedupe_key);
});

test("wiring: partial failure between ping/escalate, restart replay no duplicate", () => {
  const { core, storage, advance } = harness();
  core.assign({ ...A, role: "platform" });
  core.claim({ ...A, actor: "run-a" });
  advance(61_000);
  assert.equal(core.alarm(A).n, 1);
  advance(61_000);
  storage.failNextPut = true; // ping2 write fails: no intent persisted
  assert.equal(core.alarm(A).reason, "storage-failure");
  assert.equal(core.get(A).record.ping_intents.length, 1);
  assert.equal(core.alarm(A).n, 2); // retry decides ping2 once
  advance(400_000);
  storage.failNextPut = true; // escalate write fails
  assert.equal(core.alarm(A).reason, "storage-failure");
  assert.equal(core.get(A).record.escalate_intent, null);
  const esc = core.alarm(A);
  assert.equal(esc.decision, "escalate");
  // Restart: new core over same storage replays same intent.
  const restarted = new CoordinatorCore(storage, { now: () => 9_999_999 });
  const replay = restarted.alarm(A);
  assert.equal(replay.decision, "none");
  assert.equal(replay.intent.dedupe_key, esc.intent.dedupe_key);
  assert.equal(restarted.get(A).record.ping_intents.length, 2);
});

test("wiring: clock skew/NaN/negative and malformed intent fail closed", () => {
  let t = 1_000_000;
  const storage = new MemoryStorage();
  const core = new CoordinatorCore(storage, { now: () => t });
  core.assign({ ...A, role: "platform" });
  core.claim({ ...A, actor: "run-a" });
  t = 500_000; // clock jumps backwards past last progress
  const skew = core.alarm(A);
  assert.equal(skew.decision, "none");
  assert.equal(skew.reason, "clock-skew");
  for (const bad of [Number.NaN, -1, Number.POSITIVE_INFINITY]) {
    t = bad;
    assert.equal(core.alarm(A).reason, "invalid-argument");
  }
  t = 1_400_000;
  const key = `${A.event_id}\n${A.work_key}`;
  const raw = storage.get(key);
  raw.ping_intents = [{ bogus: true }];
  raw.ping_decisions = 1;
  storage.plantRaw(key, raw);
  assert.equal(core.alarm(A).reason, "malformed-state");
  assert.equal(core.alarm(A).fallback, "github-status");
});


console.log(`\n${passed} tests passed${process.exitCode ? " (with failures above)" : ""}`);
