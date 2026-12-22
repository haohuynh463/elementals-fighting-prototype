#!/usr/bin/env python3
"""Durable outbox for the self-checking pipeline (Issue #141 slice-1).

C4 write-ahead rule: persist ``pending`` BEFORE sending a comment/bell,
then record ``sent`` + the external id. A restart at any point resumes
from the outbox, so a trace is neither lost nor sent twice:

  enqueue -> pending --send ok--> sent (external_id recorded)
                   +--send fail-> pending (attempts+1, backoff 30/60/120s)
                   +--3 failures> dead_letter (reconciliation required)

Enqueue is idempotent on the C3 idempotency key: same key + same payload
returns the existing entry; same key + different payload is a conflict,
never a silent overwrite. Payloads carrying secret-looking material are
rejected outright (I1/G8: evidence holds ids/hashes/timestamps only).

State is one versioned JSON file written atomically (tmp + os.replace).
Delivery ids (GitHub redelivery dedupe) and idempotency keys are kept
30 days; sent evidence entries 90 days (contract.py retention rules).
Rollback/kill-switch (C4): stop using the outbox/watchdog and fall back
to hook 60s + cron 15min; no STATUS contract change is needed.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contract  # noqa: E402

STATE_VERSION = contract.STATE_VERSION


class OutboxError(Exception):
    pass


class Outbox:
    def __init__(self, path):
        self.path = str(path)
        self.state = self._load()

    # ------------------------------------------------------------ storage
    def _load(self):
        if not os.path.exists(self.path):
            return {"state_version": STATE_VERSION, "entries": {},
                    "deliveries": {}}
        with open(self.path, encoding="utf-8") as fh:
            state = json.load(fh)
        if state.get("state_version") != STATE_VERSION:
            raise OutboxError(
                f"unsupported state_version {state.get('state_version')!r}; "
                "migrate explicitly, dedupe keys must survive migration")
        state.setdefault("entries", {})
        state.setdefault("deliveries", {})
        return state

    def _save(self):
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, ensure_ascii=False, indent=1,
                      sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    # ------------------------------------------------------------- enqueue
    def enqueue(self, key, kind, payload, now):
        """Persist pending before any send. Returns (entry, duplicate)."""
        _, hits = contract.redact_payload(payload)
        if hits:
            raise OutboxError(f"payload rejected, secret/PII present: {hits}")
        digest = contract.payload_hash(payload)
        existing = self.state["entries"].get(key)
        if existing is not None:
            if existing["payload_hash"] != digest:
                raise OutboxError(
                    f"idempotency conflict for {key!r}: same key, "
                    "different payload; refusing to overwrite")
            return dict(existing), True
        entry = {
            "key": key, "kind": kind, "payload": payload,
            "payload_hash": digest, "status": "pending", "attempts": 0,
            "created_at": contract.format_ts(now),
            "next_retry_at": contract.format_ts(now),
            "external_id": None, "last_error": None,
        }
        self.state["entries"][key] = entry
        self._save()  # write-ahead: durable before the caller sends
        return dict(entry), False

    # --------------------------------------------------------------- sends
    def pending(self, now):
        """Entries due for (re)send; a restarted process resumes here."""
        now = contract.parse_ts(now)
        due = [e for e in self.state["entries"].values()
               if e["status"] == "pending"
               and contract.parse_ts(e["next_retry_at"]) <= now]
        return [dict(e) for e in sorted(due, key=lambda e: e["created_at"])]

    def mark_sent(self, key, external_id, now):
        entry = self._entry(key)
        if entry["status"] == "sent":
            if entry["external_id"] != external_id:
                raise OutboxError(
                    f"{key!r} already sent as {entry['external_id']!r}, "
                    f"conflicting external_id {external_id!r}")
            return dict(entry), True  # idempotent replay
        entry.update(status="sent", external_id=external_id,
                     sent_at=contract.format_ts(now), last_error=None)
        self._save()
        return dict(entry), False

    def mark_failed(self, key, now, error):
        """Bounded retry 30/60/120s (H1/H2), then dead_letter."""
        entry = self._entry(key)
        if entry["status"] == "sent":
            raise OutboxError(f"{key!r} already sent; failure is stale")
        entry["attempts"] += 1
        entry["last_error"] = str(error)[:300]
        delay = contract.retry_delay_seconds(entry["attempts"])
        if delay is None:
            entry["status"] = "dead_letter"
            entry["next_retry_at"] = None
        else:
            entry["status"] = "pending"
            entry["next_retry_at"] = contract.format_ts(
                contract.parse_ts(now) + timedelta(seconds=delay))
        self._save()
        return dict(entry)

    def _entry(self, key):
        try:
            return self.state["entries"][key]
        except KeyError:
            raise OutboxError(f"unknown outbox key {key!r}") from None

    # ---------------------------------------------- delivery dedupe/prune
    def record_delivery(self, delivery_id, now):
        """True if this delivery was already seen (redelivery dedupe)."""
        seen = self.state["deliveries"]
        if delivery_id in seen:
            return True
        seen[delivery_id] = contract.format_ts(now)
        self._save()
        return False

    def prune(self, now):
        """Drop dedupe state past retention; never drop pending work."""
        now = contract.parse_ts(now)
        self.state["deliveries"] = {
            k: v for k, v in self.state["deliveries"].items()
            if not contract.retention_expired(
                v, now, contract.IDEMPOTENCY_RETENTION_DAYS)}
        self.state["entries"] = {
            k: e for k, e in self.state["entries"].items()
            if e["status"] == "pending" or not contract.retention_expired(
                e.get("sent_at") or e["created_at"], now,
                contract.EVIDENCE_RETENTION_DAYS)}
        self._save()
