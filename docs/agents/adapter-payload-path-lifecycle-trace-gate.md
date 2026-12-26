# Adapter payload-path lifecycle/trace gate
Entrypoint deployed: lead_automation gọi `adapter_payload_path.Gate.process` trước renew lease/complete/alert. Payload thiếu/sai fail-closed, trace chuẩn hoá role/event/head/comment/timestamp/segment. Manifest entry bổ sung sau PR #242 QA/merge + sync checksum + canary; chưa tuyên bố production. Owner Dev-Platform, enforcement adapter validator + CI.

## Contract fail-closed (fix F1-F6, QA FAIL 8081728245 + F5/F6 queue 8086867305)

- F1: payload khong phai dict (str/list/None/...) tra {ok:false, errors:["payload_not_dict"], renew:false, complete:false}, khong crash.
- F2: target_files (claim/heartbeat/done) phai la list khong rong gom path tuong doi hop le; string tran, path absolute, .. traversal, backslash/drive, phan tu non-string/rong deu bi tu choi, khong renew.
- F3: event_id string khong rong; role/kind thuoc tap khai bao; comment_id int duong (bool bi tu choi); timestamp/ttl_deadline ISO-8601 co timezone va ttl khong truoc timestamp; progress string tu 3 tu; head bat buoc dang 40-hex cho moi kind; verdict bat buoc exact_head 40-hex bang head.
- F4: acceptance_map dict khong rong string->string; duplicate_attempts/card_count_routine int >= 0 (bool/string/am bi tu choi); heartbeat/done/verdict chi hop le sau claim cung event_id; sau khi complete, moi payload tiep theo cung event bi tu choi (event_already_completed), khong renew/complete lai. Khong co ngoai le lifecycle nao duoc Lead chot ngoai contract nay.
- Payload trung (event/comment/head/kind) bi tu choi duplicate_existing. Moi loi deu tra errors may doc duoc kem trace, renew:false, complete:false.

- F5: moi segment "." trong target_files (".", "./tools/x.py", "tools/./x.py", "tools/.", "x.py/.", alias long nhau) bi tu choi; duplicate sau canonical hoa bi tu choi; khong renew/claim repo root hoac alias trung file; reject thi zero mutation (claim hop le cung event sau do van thanh cong).
- F6: head+role duoc luu theo event_id luc claim; heartbeat/done/verdict lech head hoac role da claim bi tu choi (head_mismatch_claim/role_mismatch_claim); claim thu hai cung event_id khi event dang mo bi tu choi (event_already_claimed); reject thi zero mutation, input bien malformed type khong traceback.

Regression test: tools/lead_automation/test_adapter_payload_path.py phu tung ca F1-F6 o tren (gom fault-injection alias long, duplicate sau canonical, head/role mismatch, double-claim, malformed type). Expiry: contract nay het hieu luc khi adapter payload schema duoc Lead chot phien ban moi hoac gate duoc thay bang manifest entry da sync checksum + canary; khi do cap nhat docs nay cung PR doi code.
