# Adapter payload-path lifecycle/trace gate
Entrypoint deployed: lead_automation gọi `adapter_payload_path.Gate.process` trước renew lease/complete/alert. Payload thiếu/sai fail-closed, trace chuẩn hoá role/event/head/comment/timestamp/segment. Manifest entry bổ sung sau PR #242 QA/merge + sync checksum + canary; chưa tuyên bố production. Owner Dev-Platform, enforcement adapter validator + CI.
