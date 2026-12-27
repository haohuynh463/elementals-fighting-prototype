# deployed_sync
Canonical manifest + bootstrap sync: each role pulls exact-bytes from Git main, verifies sha256, fail-closed. See docs/agents/canonical-manifest-bootstrap-sync.md.
Invalid manifest (incl. non-string/unhashable `roles`, malformed `not_covered` schema) fails closed: writes=0, CLI prints JSON and exits 2.
