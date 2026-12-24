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
//     GitHub STATUS instead of guessing;
//   - invalid arguments (actor/id/role/timestamp) fail closed before
//     any critical section, so no lease is ever granted to a
//     null/empty/wrong-type actor;
//   - an assigned-but-unclaimed assignment past its pickup deadline
//     gets the same capped ping/escalate decisions as a silent
//     claimed one.

export const STATES = Object.freeze([
  "assigned", "claimed", "heartbeat", "done", "blocked", "escalated",
]);

const TERMINAL = new Set(["done", "blocked", "escalated"]);
export const MAX_PING_DECISIONS = 2;
// Wiring slice (event platform-coordinator-auto-escalate-wiring-20261224-2210):
// escalate only after >300s without *real* progress. Ping/escalate are
// shadow intent records (sent:false) with dedupe keys; nothing is sent.
export const ESCALATE_AFTER_MS = 300_000;
export const ALARM_MIN_MS = 60_000;
export const ALARM_MAX_MS = 120_000;

function keyOf(eventId, workKey) {
  return `${eventId}\n${workKey}`;
}

function isNonEmptyString(v) {
  return typeof v === "string" && v.trim().length > 0;
}

// Timestamps are ms-epoch numbers or null (unreported). Anything else
// (string, NaN, Infinity, negative) is invalid, never coerced.
function isTimestampOrNull(v) {
  return v === null || (typeof v === "number" && Number.isFinite(v) && v >= 0);
}

function isValidHistoryEntry(h) {
  return h && typeof h === "object" && !Array.isArray(h)
    && isNonEmptyString(h.state)
    && typeof h.at === "number" && Number.isFinite(h.at) && h.at >= 0
    && (h.actor === undefined || isNonEmptyString(h.actor))
    && (h.fence === undefined || (Number.isInteger(h.fence) && h.fence >= 1))
    && (h.n === undefined || (Number.isInteger(h.n) && h.n >= 1))
    && (h.progress === undefined || typeof h.progress === "boolean");
}

function isValidIntent(v, eventId, kind, attempt) {
  return v && typeof v === "object" && !Array.isArray(v)
    && v.kind === kind
    && v.event_id === eventId
    && v.attempt === attempt
    && v.dedupe_key === (kind === "ping"
      ? `${eventId}:ping:${attempt}` : `${eventId}:escalate`)
    && v.channel === (kind === "ping" ? "worker-direct" : "muse-connection")
    && v.shadow === true && v.sent === false
    && typeof v.at === "number" && Number.isFinite(v.at) && v.at >= 0;
}

function makeIntent(record, kind, attempt, at) {
  return {
    kind,
    channel: kind === "ping" ? "worker-direct" : "muse-connection",
    dedupe_key: kind === "ping"
      ? `${record.event_id}:ping:${attempt}` : `${record.event_id}:escalate`,
    event_id: record.event_id, work_key: record.work_key,
    role: record.role, attempt, at, shadow: true, sent: false,
  };
}

// Measured per-decision overhead (acceptance: ms/request/token-proxy).
// Shadow decisions make zero network requests; token_proxy estimates
// the intent payload at ~4 chars/token. Never fabricated as a send.
function decisionOverhead(started, intent) {
  const payload = intent ? JSON.stringify(intent).length : 0;
  return {
    latency_ms: Math.max(0, performance.now() - started),
    requests: 0,
    token_proxy: Math.ceil(payload / 4),
  };
}

// Full persisted-record schema (F2). Every field the core reads is
// type-checked, ids must match the storage key they were loaded from,
// and cross-field invariants (a claimed/heartbeat record has a lease
// owner, live states carry an alarm deadline, timestamps are ordered)
// hold. Anything else is malformed and fails closed in #load: no
// throw, no NaN fence, no mutation, no write to another key.
function isValidRecord(r, eventId, workKey) {
  if (!r || typeof r !== "object" || Array.isArray(r)) return false;
  if (!isNonEmptyString(r.event_id) || r.event_id !== eventId) return false;
  if (!isNonEmptyString(r.work_key) || r.work_key !== workKey) return false;
  if (!isNonEmptyString(r.role)) return false;
  if (!STATES.includes(r.state)) return false;
  if (!Number.isInteger(r.fence) || r.fence < 0) return false;
  if (!Number.isInteger(r.ping_decisions)
      || r.ping_decisions < 0 || r.ping_decisions > MAX_PING_DECISIONS) return false;
  if (!(r.lease_owner === null || isNonEmptyString(r.lease_owner))) return false;
  if (r.lease_owner !== null && r.fence < 1) return false;
  for (const f of ["assigned_at", "wake_at", "ack_at", "claimed_at",
                   "last_heartbeat_at", "alarm_deadline", "last_alarm_epoch"]) {
    if (!isTimestampOrNull(r[f])) return false;
  }
  // The two assign-time stamps must be ordered (validated in assign()
  // too). Later stamps come from the local clock, which may skew
  // against a reported assigned_at; segments() reports such a segment
  // as "unknown" rather than negative, so ordering is not enforced
  // for ack/claimed/heartbeat stamps here.
  if (r.assigned_at !== null && r.wake_at !== null
      && r.wake_at < r.assigned_at) return false;
  if (r.reserve !== null) {
    const v = r.reserve;
    if (!v || typeof v !== "object" || Array.isArray(v)) return false;
    if (!isNonEmptyString(v.actor)) return false;
    if (!Number.isInteger(v.fence) || v.fence <= r.fence) return false;
    if (!(typeof v.at === "number" && Number.isFinite(v.at) && v.at >= 0)) return false;
    if (r.lease_owner !== null) return false; // reserve XOR live lease
  }
  // Wiring fields: optional on pre-wiring persisted records (migrated
  // in #load), strictly validated when present.
  if (r.last_progress_at !== undefined
      && !isTimestampOrNull(r.last_progress_at)) return false;
  if (r.last_progress_hash !== undefined
      && !(r.last_progress_hash === null
           || isNonEmptyString(r.last_progress_hash))) return false;
  if (r.ping_intents !== undefined) {
    if (!Array.isArray(r.ping_intents)
        || r.ping_intents.length > MAX_PING_DECISIONS) return false;
    for (const [i, intent] of r.ping_intents.entries()) {
      if (!isValidIntent(intent, r.event_id, "ping", i + 1)) return false;
    }
    if (r.ping_intents.length !== r.ping_decisions) return false;
  }
  if (r.escalate_intent !== undefined && r.escalate_intent !== null
      && !isValidIntent(r.escalate_intent, r.event_id, "escalate", 1)) {
    return false;
  }
  if (!Array.isArray(r.history) || r.history.length === 0) return false;
  if (!r.history.every(isValidHistoryEntry)) return false;
  // State/field consistency.
  if (r.state === "assigned") {
    if (r.lease_owner !== null || r.ack_at !== null || r.claimed_at !== null
        || r.last_heartbeat_at !== null) return false;
    if (r.alarm_deadline === null) return false; // pickup-stall alarm armed
  }
  if (r.state === "claimed" || r.state === "heartbeat") {
    if (!isNonEmptyString(r.lease_owner)) return false;
    if (r.ack_at === null || r.claimed_at === null
        || r.last_heartbeat_at === null) return false;
    if (r.alarm_deadline === null) return false;
  }
  if (r.state === "done" || r.state === "blocked") {
    if (!isNonEmptyString(r.lease_owner) || r.claimed_at === null) return false;
  }
  return true;
}

function invalidArgument() {
  return { ok: false, reason: "invalid-argument", fallback: "github-status" };
}

function validIds(eventId, workKey) {
  return isNonEmptyString(eventId) && isNonEmptyString(workKey);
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

  #now() {
    const t = this.now();
    return (typeof t === "number" && Number.isFinite(t) && t >= 0) ? t : null;
  }

  #load(eventId, workKey) {
    let raw;
    try {
      raw = this.storage.get(keyOf(eventId, workKey));
    } catch {
      return { record: null, malformed: true, fallback: "github-status" };
    }
    if (raw === undefined) return { record: null };
    if (!isValidRecord(raw, eventId, workKey)) {
      // Fail closed: never guess at malformed state. Caller falls back
      // to GitHub STATUS, which stays authoritative in shadow mode.
      return { record: null, malformed: true, fallback: "github-status" };
    }
    // Migrate pre-wiring records in memory; persisted on next save.
    if (raw.last_progress_at === undefined) {
      raw.last_progress_at = raw.last_heartbeat_at ?? raw.claimed_at
        ?? raw.assigned_at ?? null;
    }
    if (raw.last_progress_hash === undefined) raw.last_progress_hash = null;
    if (raw.ping_intents === undefined) {
      // Rebuild intent records for pings decided before this slice so
      // dedupe keys stay stable across restart/replay.
      raw.ping_intents = Array.from(
        { length: raw.ping_decisions },
        (_, i) => makeIntent(raw, "ping", i + 1,
          raw.last_alarm_epoch ?? raw.assigned_at ?? 0));
    }
    if (raw.escalate_intent === undefined) raw.escalate_intent = null;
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
  assign({ event_id, work_key, role, assigned_at = null, wake_at = null } = {}) {
    // F3: validate id/role/timestamps before touching storage. A bad
    // assign creates nothing instead of poisoning later operations.
    if (!validIds(event_id, work_key) || !isNonEmptyString(role)) {
      return invalidArgument();
    }
    if (!isTimestampOrNull(assigned_at) || !isTimestampOrNull(wake_at)) {
      return invalidArgument();
    }
    if (assigned_at !== null && wake_at !== null && wake_at < assigned_at) {
      return invalidArgument();
    }
    const t = this.#now();
    if (t === null) return invalidArgument();
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (record) return { ok: true, duplicate: true, record };
    const rec = {
      event_id, work_key, role,
      state: "assigned", fence: 0, lease_owner: null,
      assigned_at, wake_at, ack_at: null, claimed_at: null,
      last_heartbeat_at: null, ping_decisions: 0,
      last_progress_at: assigned_at ?? t, last_progress_hash: null,
      ping_intents: [], escalate_intent: null,
      // Assigned-stall alarm: an unclaimed assignment gets the same
      // ping/escalate treatment as a silent claimed one. The pickup
      // deadline runs from the reported assign time when known.
      alarm_deadline: (assigned_at ?? t) + ALARM_MIN_MS,
      last_alarm_epoch: null,
      reserve: null, history: [{ state: "assigned", at: t }],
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
  claim({ event_id, work_key, actor, reserveOnly = false } = {}) {
    // F1: actor (and ids) must be non-empty strings before the
    // critical section. A null/empty/wrong-type actor previously
    // received a lease while lease_owner stayed null, so a second
    // claim also won — two live leases. Fail closed instead.
    if (!validIds(event_id, work_key) || !isNonEmptyString(actor)
        || typeof reserveOnly !== "boolean") {
      return invalidArgument();
    }
    const reserveAt = this.#now();
    if (reserveAt === null) return invalidArgument();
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
      reserve: { actor, fence, at: reserveAt },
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
    const t = this.#now();
    if (t === null) return invalidArgument();
    const claimed = {
      ...reserved,
      state: "claimed",
      fence,
      lease_owner: actor,
      reserve: null,
      ack_at: record.ack_at ?? t,
      claimed_at: t,
      last_heartbeat_at: t,
      last_progress_at: t,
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
  recover({ event_id, work_key } = {}) {
    if (!validIds(event_id, work_key)) return invalidArgument();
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
  transition({ event_id, work_key, actor, fence, to,
               progress, progress_hash } = {}) {
    if (!validIds(event_id, work_key) || !isNonEmptyString(actor)
        || !Number.isInteger(fence) || fence < 0) {
      return invalidArgument();
    }
    if (progress !== undefined && typeof progress !== "boolean") {
      return invalidArgument();
    }
    if (progress_hash !== undefined && progress_hash !== null
        && !isNonEmptyString(progress_hash)) {
      return invalidArgument();
    }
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
    const t = this.#now();
    if (t === null) return invalidArgument();
    // Real progress resets the escalate clock; an empty heartbeat
    // (progress:false, or an unchanged progress_hash) does not.
    // Omitting both keeps the legacy heartbeat = progress behaviour.
    const hashChanged = isNonEmptyString(progress_hash)
      && progress_hash !== record.last_progress_hash;
    const realProgress = to !== "heartbeat" || progress === true
      || hashChanged
      || (progress === undefined && progress_hash === undefined);
    if (to === "heartbeat" && !realProgress) {
      const noted = {
        ...record,
        history: [...record.history,
          { state: "heartbeat-empty", at: t, actor, fence, progress: false }],
      };
      try {
        this.#save(noted);
      } catch {
        return { ok: false, reason: "storage-failure", fallback: "github-status" };
      }
      return { ok: true, decision: "heartbeat-empty",
               progress: false, record: noted };
    }
    const next = {
      ...record,
      state: to,
      last_heartbeat_at: to === "heartbeat" ? t : record.last_heartbeat_at,
      last_progress_at: to === "heartbeat" ? t : record.last_progress_at,
      last_progress_hash: hashChanged
        ? progress_hash : record.last_progress_hash,
      alarm_deadline: to === "heartbeat" ? t + ALARM_MIN_MS : null,
      history: [...record.history,
        { state: to, at: t, actor, fence, progress: true }],
    };
    try {
      this.#save(next);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, progress: to === "heartbeat", record: next };
  }

  // Fence-checked resume: only the current lease holder may ask the
  // coordinator to re-evaluate ping/escalate for its assignment. A
  // losing/stale run cannot ping, escalate, or commit through here;
  // transition() already fence-checks commits (done/blocked).
  resume({ event_id, work_key, actor, fence } = {}) {
    if (!validIds(event_id, work_key) || !isNonEmptyString(actor)
        || !Number.isInteger(fence) || fence < 0) {
      return invalidArgument();
    }
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) {
      return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    }
    if (record.lease_owner !== actor || record.fence !== fence) {
      return { ok: false, reason: "stale-fence",
               current_fence: record.fence, record };
    }
    return this.alarm({ event_id, work_key, actor, fence });
  }

  // Alarm handler (DO `alarm()` in production; called directly in
  // shadow/tests). Wiring semantics:
  //   - at most MAX_PING_DECISIONS (2) direct ping intents per
  //     event_id, deduped by `event_id:ping:<attempt>`; a third
  //     evaluation never creates another ping;
  //   - after >ESCALATE_AFTER_MS (300s) without real progress,
  //     exactly one Muse Connection escalate *intent* (shadow,
  //     sent:false) deduped by `event_id:escalate`;
  //   - assigned-but-unclaimed stalls follow the same path;
  //   - replay/restart returns the stored intent, never a duplicate;
  //   - optional actor+fence: a stale/losing run is rejected and
  //     creates no ping/escalate intent;
  //   - clock skew (now before last real progress) fails closed.
  alarm({ event_id, work_key, actor, fence } = {}) {
    const started = performance.now();
    if (!validIds(event_id, work_key)) return invalidArgument();
    if (actor !== undefined && !isNonEmptyString(actor)) {
      return invalidArgument();
    }
    if (fence !== undefined && (!Number.isInteger(fence) || fence < 0)) {
      return invalidArgument();
    }
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    if (actor !== undefined
        && (record.lease_owner !== actor || record.fence !== fence)) {
      return { ok: false, reason: "stale-fence",
               current_fence: record.fence, record,
               overhead: decisionOverhead(started, null) };
    }
    if (TERMINAL.has(record.state)) {
      // Replay after escalate returns the same deduped intent.
      return { ok: true, decision: "none", reason: `state-${record.state}`,
               duplicate: record.escalate_intent !== null,
               intent: record.escalate_intent, record,
               overhead: decisionOverhead(started, record.escalate_intent) };
    }
    const t = this.#now();
    if (t === null) return invalidArgument();
    const lastProgress = record.last_progress_at
      ?? record.last_heartbeat_at ?? record.claimed_at
      ?? record.assigned_at;
    if (lastProgress !== null && t < lastProgress) {
      return { ok: true, decision: "none", reason: "clock-skew",
               record, overhead: decisionOverhead(started, null) };
    }
    if (t < record.alarm_deadline) {
      return { ok: true, decision: "none", reason: "not-due", record,
               overhead: decisionOverhead(started, null) };
    }
    const silenceMs = lastProgress === null ? null : t - lastProgress;
    if (silenceMs !== null && silenceMs > ESCALATE_AFTER_MS) {
      if (record.escalate_intent) {
        return { ok: true, decision: "none", reason: "escalate-replay",
                 duplicate: true, intent: record.escalate_intent, record,
                 overhead: decisionOverhead(started, record.escalate_intent) };
      }
      const intent = makeIntent(record, "escalate", 1, t);
      const escalated = {
        ...record, state: "escalated", alarm_deadline: null,
        last_alarm_epoch: record.alarm_deadline,
        escalate_intent: intent,
        history: [...record.history, { state: "escalated", at: t }],
      };
      try {
        this.#save(escalated);
      } catch {
        // Partial failure: no intent persisted, retry decides once.
        return { ok: false, reason: "storage-failure", fallback: "github-status" };
      }
      return { ok: true, decision: "escalate", intent,
               record: escalated,
               overhead: decisionOverhead(started, intent) };
    }
    const epoch = record.alarm_deadline;
    if (record.last_alarm_epoch === epoch) {
      return { ok: true, decision: "none", reason: "alarm-replay", record,
               overhead: decisionOverhead(started, null) };
    }
    if (record.ping_decisions >= MAX_PING_DECISIONS) {
      // Ping cap reached but 300s silence not yet elapsed: wait for
      // the escalate instant instead of pinging a third time or
      // escalating early.
      const waitUntil = lastProgress === null
        ? t + ALARM_MIN_MS : lastProgress + ESCALATE_AFTER_MS + 1;
      const waiting = { ...record, alarm_deadline: waitUntil,
                        last_alarm_epoch: epoch };
      try {
        this.#save(waiting);
      } catch {
        return { ok: false, reason: "storage-failure", fallback: "github-status" };
      }
      return { ok: true, decision: "none",
               reason: "ping-cap-wait-escalate", record: waiting,
               overhead: decisionOverhead(started, null) };
    }
    const n = record.ping_decisions + 1;
    const intent = makeIntent(record, "ping", n, t);
    const interval = Math.min(ALARM_MAX_MS, Math.max(ALARM_MIN_MS, ALARM_MIN_MS));
    const pinged = {
      ...record,
      ping_decisions: n,
      ping_intents: [...record.ping_intents, intent],
      last_alarm_epoch: epoch,
      alarm_deadline: t + interval,
      history: [...record.history,
        { state: "ping-decision", at: t, n }],
    };
    try {
      this.#save(pinged);
    } catch {
      return { ok: false, reason: "storage-failure", fallback: "github-status" };
    }
    return { ok: true, decision: "ping", n, intent, record: pinged,
             overhead: decisionOverhead(started, intent) };
  }

  // Pickup-latency segments with honest unknowns: a segment is only
  // computed when both endpoints were actually reported.
  segments({ event_id, work_key } = {}) {
    if (!validIds(event_id, work_key)) return invalidArgument();
    const { record, malformed, fallback } = this.#load(event_id, work_key);
    if (malformed) return { ok: false, reason: "malformed-state", fallback };
    if (!record) return { ok: false, reason: "unknown-assignment", fallback: "github-status" };
    // F3: a segment is a finite non-negative number or "unknown" —
    // never NaN, never negative. (Persisted wrong-type/reversed
    // timestamps already fail closed as malformed-state in #load;
    // this is defence in depth.)
    const seg = (a, b) => (
      typeof a !== "number" || typeof b !== "number"
      || !Number.isFinite(a) || !Number.isFinite(b) || b < a)
      ? "unknown" : b - a;
    return {
      ok: true,
      assign_to_wake_ms: seg(record.assigned_at, record.wake_at),
      wake_to_ack_ms: seg(record.wake_at, record.ack_at),
      assign_to_claim_ms: seg(record.assigned_at, record.claimed_at),
    };
  }

  get({ event_id, work_key } = {}) {
    if (!validIds(event_id, work_key)) return invalidArgument();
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
