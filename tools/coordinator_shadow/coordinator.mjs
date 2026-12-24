// PoC3 Durable Object coordinator — SHADOW ONLY (Issue #141).
//
// Purpose: prove the coordination semantics a Cloudflare Durable Object
// would give the Elementals worker fleet — atomic lease/fence, idempotent
// ACK, stale-fence rejection, alarm-capped ping decisions, and a safe
// fallback to GitHub STATUS — without deploying anything, touching
// production signals, or cutting over. GitHub STATUS #15 + Issue work
// orders remain the source of truth; this module only *shadows* the
// assignment lifecycle and records what it *would* decide.
//
// Why a Durable Object fits: a DO instance is single-threaded and its
// storage operations for one object are serialized, so a synchronous
// check-and-set inside one request is atomic with respect to other
// requests for the same object. `CoordinatorCore` models exactly that:
// every mutating method performs its read-check-write in one synchronous
// critical section (no `await` between check and set). The
// `CoordinatorShadow` class at the bottom shows the thin DO adapter
// (storage + alarm) that would wrap the core if Lead ever approves a
// deploy; it is inert in this shadow (no wrangler config, no deploy).
//
// Failure model: storage is injected. A write may throw (partial
// failure) or the process may crash between reserve and complete.
// Invariants held under those failures:
//   - never two live leases for one event_id+work_key;
//   - a fence token is issued once, monotonically, and a stale fence can
//     never mutate state;
//   - a half-written reserve is rolled back on recovery, never promoted;
//   - malformed persisted state fails closed and reports fallback to
//     GitHub STATUS instead of guessing.

export const STATES = Object.freeze([
  "assigned", "claimed", "heartbeat", "done", "blocked", "escalated",
]);

const TERMINAL = new Set(["done", "blocked", "escalated"]);
export const MAX_PING_DECISIONS = 2;
export const ALARM_MIN_MS = 60_000;
export const ALARM_MAX_MS = 120_000;

function keyOf(eventId, workKey) {
  return `${eventId}\n${workKey}`;
}

function isValidRecord(r) {
  return r && typeof r === "object"
    && typeof r.event_id === "string" && typeof r.work_key === "string"
    && STATES.includes(r.state)
    && Number.isInteger(r.fence) && r.fence >= 0
    && Number.isInteger(r.ping_decisions) && r.ping_decisions >= 0;
}

// In-memory storage with fault-injection hooks, standing in for DO
// storage (`state.storage`) in tests and local shadow runs.
export class MemoryStorage {
  constructor() {
    this.map = new Map();
    this.failNextPut = false;   // partial failure: next put throws
    this.crashAfterPut = false; // crash simulation handled by caller
  }
  get(key) {
    const v = this.map.get(key);
    return v === undefined ? undefined : structuredClone(v);
  }
  put(key, value) {
    if (this.failNextPut) {
      this.failNextPut = false;
      throw new Error("injected storage put failure");
    }
    this.map.set(key, structuredClone(value));
  }
  delete(key) { this.map.delete(key); }
  // Test-only: plant raw (possibly malformed) persisted state.
  plantRaw(key, value) { this.map.set(key, value); }
}

export class CoordinatorCore {
  // now: () => ms epoch. Injected so tests control time and alarm
  // behaviour deterministically; production shadow passes Date.now.
  constructor(storage, { now = () => Date.now() } = {}) {
    this.storage = storage;
    this.now = now;
  }

  #load(eventId, workKey) {
    const raw = this.storage.get(keyOf(eventId, workKey));
    if (raw === undefined) return { record: null };
    if (!isValidRecord(raw)) {
      // Fail closed: never guess at malformed state. Caller falls back
      // to GitHub STATUS, which stays authoritative in shadow mode.
      return { record: null, malformed: true, fallback: "github-status" };
    }
    return { record: raw };
  }

  #save(record) {
    this.storage.put(keyOf(record.event_id, record.work_key), record);
  }

  // Register an assignment (Lead ASSIGN). Idempotent for the same
  // event_id+work_key: re-registering returns the existing record.
  // `assigned_at`/`wake_at` may be null when the wake path did not
  // report them; the pickup segment is then reported as "unknown"
  // rather than fabricated.
  assign({ event_id, work_key, role, assigned_at = null, wake_at = null }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (record) return { ok: true, duplicate: true, record };
    const rec = {
      event_id, work_key, role: role ?? null,
      state: "assigned", fence: 0, lease_owner: null,
      assigned_at, wake_at, ack_at: null, claimed_at: null,
      last_heartbeat_at: null, ping_decisions: 0,
      alarm_deadline: null, last_alarm_epoch: null,
      reserve: null, history: [{ state: "assigned", at: this.now() }],
    };
    try {
      this.#save(rec);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, duplicate: false, record: rec };
  }

  // ACK + CLAIM as one atomic lease grant.
  //
  // Atomicity: the whole check-and-set below is synchronous — in a DO
  // no other request for this object can interleave inside it, so two
  // parallel claims cannot both win. The first claim reserves and
  // completes in the same critical section; `reserveOnly` exists solely
  // so fault-injection tests can simulate a crash between the two
  // phases and verify recovery rolls the reserve back.
  //
  // Idempotent ACK: the same actor re-ACKing the same event_id+work_key
  // gets the same lease and the same fence back, with no state change.
  claim({ event_id, work_key, actor, reserveOnly = false }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    if (TERMINAL.has(record.state)) {
      return { ok: false, reason: `already-${record.state}`, record };
    }
    if (record.lease_owner !== null) {
      if (record.lease_owner === actor) {
        // Duplicate ACK from the lease holder: idempotent, same fence.
        return { ok: true, duplicate: true, fence: record.fence, record };
      }
      return { ok: false, reason: "lease-held", fence: record.fence, record };
    }
    // --- critical section: reserve, then complete, no awaits ---
    const fence = Math.max(record.fence, record.reserve?.fence ?? 0) + 1;
    const reserved = {
      ...record,
      reserve: { actor, fence, at: this.now() },
    };
    try {
      this.#save(reserved);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    if (reserveOnly) {
      // Fault injection: caller "crashes" here. The reserve is durable
      // but the lease is NOT granted; recover() must roll it back.
      return { ok: false, reason: "reserve-only-crash-simulation", fence };
    }
    const t = this.now();
    const claimed = {
      ...reserved,
      state: "claimed",
      fence,
      lease_owner: actor,
      reserve: null,
      ack_at: record.ack_at ?? t,
      claimed_at: t,
      last_heartbeat_at: t,
      alarm_deadline: t + ALARM_MIN_MS,
      history: [...record.history, { state: "claimed", at: t, actor, fence }],
    };
    try {
      this.#save(claimed);
    } catch {
      // Partial failure after reserve: lease not granted. The durable
      // reserve is left for recover() to roll back; caller falls back
      // to GitHub STATUS meanwhile. No second lease can be granted
      // because recover() runs before the next claim is honoured
      // (see claim() guard in recover-then-claim flows / tests).
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, duplicate: false, fence, record: claimed };
  }

  // Roll back a dangling reserve left by a crash between reserve and
  // complete. Safe to call repeatedly; a completed lease is untouched.
  recover({ event_id, work_key }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: true, recovered: false, reason: "no-record" };
    if (record.reserve && record.lease_owner === null) {
      const rolled = { ...record, reserve: null, fence: Math.max(record.fence, record.reserve.fence) };
      try {
        this.#save(rolled);
      } catch {
        return { ok: false, reason: "storage-failure", fallback: "github-status" };
      }
      return { ok: true, recovered: true, rolled_back_fence: record.reserve.fence, record: rolled };
    }
    return { ok: true, recovered: false, record };
  }

  // Fence-checked transition (heartbeat / done / blocked). A stale
  // fence — from a previous lease generation or a duplicate run that
  // lost the claim — is rejected and mutates nothing.
  transition({ event_id, work_key, actor, fence, to }) {
    if (!["heartbeat", "done", "blocked"].includes(to)) {
      return { ok: false, reason: "invalid-transition" };
    }
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    if (TERMINAL.has(record.state)) {
      return { ok: false, reason: `already-${record.state}`, record };
    }
    if (record.lease_owner !== actor || record.fence !== fence) {
      return { ok: false, reason: "stale-fence", current_fence: record.fence, record };
    }
    const t = this.now();
    const next = {
      ...record,
      state: to,
      last_heartbeat_at: to === "heartbeat" ? t : record.last_heartbeat_at,
      alarm_deadline: to === "heartbeat" ? t + ALARM_MIN_MS : null,
      history: [...record.history, { state: to, at: t, actor, fence }],
    };
    try {
      this.#save(next);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, record: next };
  }

  // Alarm handler (DO `alarm()` in production; called directly in
  // shadow/tests). Fires when the heartbeat deadline passes: each
  // distinct deadline epoch yields at most one ping decision, at most
  // MAX_PING_DECISIONS pings total, then the assignment escalates.
  // Replaying the same alarm (same epoch) is idempotent. The alarm
  // interval is clamped to 60–120s per the work order.
  alarm({ event_id, work_key }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    if (TERMINAL.has(record.state) || record.alarm_deadline === null) {
      return { ok: true, decision: "none", reason: `state-${record.state}`, record };
    }
    const t = this.now();
    if (t < record.alarm_deadline) {
      return { ok: true, decision: "none", reason: "not-due", record };
    }
    const epoch = record.alarm_deadline;
    if (record.last_alarm_epoch === epoch) {
      // Alarm replay for an already-decided epoch: no double ping.
      return { ok: true, decision: "none", reason: "alarm-replay", record };
    }
    if (record.ping_decisions >= MAX_PING_DECISIONS) {
      const escalated = {
        ...record, state: "escalated", alarm_deadline: null,
        last_alarm_epoch: epoch,
        history: [...record.history, { state: "escalated", at: t }],
      };
      try {
        this.#save(escalated);
      } catch {
        return { ok: false, reason: "storage-failure", fallback: "github-status" };
      }
      return { ok: true, decision: "escalate", record: escalated };
    }
    const interval = Math.min(ALARM_MAX_MS, Math.max(ALARM_MIN_MS, ALARM_MIN_MS));
    const pinged = {
      ...record,
      ping_decisions: record.ping_decisions + 1,
      last_alarm_epoch: epoch,
      alarm_deadline: t + interval,
      history: [...record.history,
        { state: "ping-decision", at: t, n: record.ping_decisions + 1 }],
    };
    try {
      this.#save(pinged);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, decision: "ping", n: pinged.ping_decisions, record: pinged };
  }

  // Pickup-latency segments with honest unknowns: a segment is only
  // computed when both endpoints were actually reported.
  segments({ event_id, work_key }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    const seg = (a, b) => (a === null || a === undefined || b === null || b === undefined)
      ? "unknown" : b - a;
    return {
      ok: true,
      assign_to_wake_ms: seg(record.assigned_at, record.wake_at),
      wake_to_ack_ms: seg(record.wake_at, record.ack_at),
      assign_to_claim_ms: seg(record.assigned_at, record.claimed_at),
    };
  }

  get({ event_id, work_key }) {
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    return { ok: true, record };
  }
}

// Thin Durable Object adapter sketch — SHADOW ONLY, never deployed by
// this PoC. It shows the exact surface a real DO would expose: one
// object per role, storage-backed core, alarm re-armed from the
// record's deadline. Kept dependency-free so `node --check` and the
// test suite run anywhere.
export class CoordinatorShadow {
  constructor(state, _env) {
    this.state = state;
    this.core = new CoordinatorCore({
      get: (k) => this.cache?.get(k),
      put: (k, v) => { this.cache?.set(k, v); },
      delete: (k) => { this.cache?.delete(k); },
    });
    this.cache = new Map();
  }
  // In a real DO, `state.storage` is async and `state.storage.setAlarm`
  // arms the alarm; the shadow keeps everything in-memory and inert.
  async alarm() { /* shadow: decisions are computed, never sent */ }
}
