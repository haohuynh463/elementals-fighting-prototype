"""Agent-helper adapter for the lifecycle trace gate (Issue #141).

The canonical helper payload path (``agent_helper.py``, checksum-pinned
in the contract registry) must reject CLAIM/HEARTBEAT/DONE payloads
missing lifecycle fields at the source.  Editing that pinned file
requires a contract/checksum rollout outside this slice's target
files, so the enforcement logic lives in
``tools/agent_observability/trace_gate.py`` and this adapter exposes it
to the helper side without duplicating the schema:

- ``validate_payload_fields(kind, fields)`` raises ``ValueError``
  naming every missing lifecycle field; call it before consuming a
  claim token / writing pending state so a rejected payload loses
  nothing and can be corrected and retried.
- ``validate_comment_text(body)`` does the same for a rendered comment.
- CLI passthrough: ``python3 tools/agent_helper/lifecycle_gate.py
  check-comment --file <path>`` (exit 2 = rejected, see trace_gate).

Stdlib only, no network, no secrets, comment text is data, never
executed.  Until the payload path calls this adapter in a rollout and
QA verifies exact-head, this is a wired gate ready for cutover, not a
claim that every deployed run already passes through it.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_GATE_PATH = (Path(__file__).resolve().parent.parent
              / "agent_observability" / "trace_gate.py")
_spec = importlib.util.spec_from_file_location("trace_gate", _GATE_PATH)
trace_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trace_gate)

_KIND_TO_STAGE = {"claim": "claim", "heartbeat": "heartbeat",
                  "done": "done", "blocked": "blocked",
                  "needs_help": "blocked"}


def validate_payload_fields(kind, fields):
    """Raise ValueError if a helper payload lacks lifecycle fields."""
    stage = _KIND_TO_STAGE.get(kind)
    if stage is None:
        raise ValueError(f"unknown_lifecycle_kind:{kind}")
    event = trace_gate.lifecycle.TraceEvent(
        stage=stage, at="1970-01-01T00:00:00+00:00", fields=dict(fields))
    missing = trace_gate.lifecycle.validate_event(event)
    if missing:
        raise ValueError(
            f"missing_lifecycle_fields:{stage}:{','.join(missing)}")
    return True


def validate_comment_text(body, stage=None):
    stage, missing = trace_gate.validate_comment(body, stage)
    if missing:
        raise ValueError(
            f"missing_lifecycle_fields:{stage}:{','.join(missing)}")
    return True


if __name__ == "__main__":
    raise SystemExit(trace_gate.main(sys.argv[1:]))
