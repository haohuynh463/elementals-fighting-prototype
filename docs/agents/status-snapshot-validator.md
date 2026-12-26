# STATUS snapshot validator (Issue #141)

Validator fail-closed cho bản chụp STATUS Issue #15, dùng trước khi
Space/báo cáo tiến độ đọc trạng thái đội. Slice này chỉ thêm validator
+ test + tài liệu này; không tự sửa Space/STATUS, không tuyên bố
production cho tới khi QA verdict PASS exact-head, Lead merge và bước
sync/wiring riêng (nếu có) hoàn tất.

## Chạy

```bash
python3 tools/agents/status_snapshot/status_snapshot_validator.py \
  --file status-snapshot.md \
  --expected-seq 1177 \
  --max-age-seconds 3600
# hoặc đọc snapshot từ stdin khi không có --file
```

- `--expected-seq`: seq tối thiểu kỳ vọng (seq đã thấy lần đọc trước);
  snapshot có seq nhỏ hơn bị từ chối (`seq_regressed`).
- `--max-age-seconds`: ngưỡng tuổi tối đa của `updated:`; cũ hơn bị
  từ chối (`updated_stale`). Không truyền thì không kiểm tra tuổi,
  nhưng `updated:` naive hoặc ở tương lai vẫn fail.
- `--now`: mốc thời gian ISO có múi giờ để kiểm chứng xác định
  (test/fault-injection); mặc định là thời gian hệ thống.

Kết quả là một dòng JSON: `status` (`pass`/`fail_closed`), `errors`
(danh sách `{code, detail}` máy đọc được), `seq`, `updated`, `main`,
`open_prs` và tóm tắt từng vai. Exit code `0` khi pass, khác `0` khi
fail-closed (kể cả snapshot không đọc được).

## Luật kiểm tra

Chỉ khối header trước mục `##` đầu tiên của thân STATUS được parse.

- Header: `updated:` ISO có múi giờ, không ở tương lai, không cũ hơn
  ngưỡng được cấp; `main:` hex 7–40 ký tự; `open_PRS:` số nguyên
  không âm (chuỗi/float/bool/số khổng lồ đều fail); `agent-status:`
  chứa đúng một token `seq=<số nguyên dương>` strict (float/hậu tố/
  token `seq=` trùng/số khổng lồ đều fail-closed `invalid_seq`),
  không lùi so với `--expected-seq`.
- Đúng 5 vai worker, mỗi vai một dòng: Dev-Gameplay,
  Dev-Presentation, Dev-Platform, QA, Character/Content. Thiếu vai
  (`missing_role`) hoặc trùng dòng vai (`duplicate_role`) đều fail.
  Dòng `Lead:` được phép tồn tại một lần nhưng không được mang
  assignment đang active (`lead_as_worker`): Lead không phải worker.
  Mọi dòng dạng vai khác trong header (vai lạ như `Dev-Foo:` hoặc sai
  hoa/thường như `qa:`) đều fail-closed `unknown_role`, và `event_id`
  của dòng đó vẫn bị đối chiếu trùng (`duplicate_event_id`).
- Vai ở trạng thái active (`assigned`, `pickup-late`, `claimed`,
  `working`, `long-running`, `blocked`, `needs-help`) phải có
  `assigned:#N`, `event_id`, `work_key`, `checkpoint`/`deadline` ISO
  có múi giờ và `checkpoint <= deadline`.
- Vai `idle`/`done` không được mang `assigned`/`event_id`/`work_key`
  đang active.
- Hai vai không được trùng `event_id` (`duplicate_event_id`).
- Trường thiếu/hỏng/trùng trong dòng vai hoặc header đều fail-closed
  kèm mã lỗi; validator không suy diễn giá trị mặc định. Snapshot
  non-UTF8 hoặc số khổng lồ ở `seq=`/`open_PRS:` cũng ra một dòng
  JSON `fail_closed` exit khác 0, không traceback.

Fault-injection tương ứng nằm ở
`tools/agents/status_snapshot/test_status_snapshot_validator.py`:
thiếu vai, trùng vai, Lead làm worker, trùng `event_id`, seq lùi,
`updated` stale/naive/future, assigned thiếu `event_id`/`work_key`,
idle còn event active, `open_PRS` sai kiểu, `main` sai định dạng,
checkpoint sau deadline, snapshot rỗng/hỏng, seq token không strict
(float/hậu tố/trùng), vai lạ/vai thường-thấp, non-UTF8 và số khổng lồ
ở `seq=`/`open_PRS:`, cùng exit code CLI.

## Enforcement / owner / expiry

- Enforcement point: bước refresh của Space/báo cáo tiến độ gọi
  validator này trên bản chụp STATUS #15 cùng với progress-snapshot
  validator (PR #246) trước khi hiển thị trạng thái đội; snapshot
  fail-closed thì giữ nguyên bản hiển thị cũ kèm cảnh báo stale,
  không hiển thị trạng thái suy diễn. Slice này chưa wiring vào
  Space — wiring là bước riêng sau QA PASS + merge.
- Owner: Dev-Presentation (validator + tài liệu); Lead giữ STATUS
  #15 và quyết định ngưỡng `max-age-seconds`/`expected-seq` khi gọi.
- Expiry/review: rà lại khi định dạng header STATUS hoặc danh sách
  vai worker thay đổi trong `docs/agents/contract.json`, hoặc khi
  Space refresh đổi điểm gọi; validator lệch contract thì sửa bằng
  PR riêng qua QA exact-head, không sửa trực tiếp `main`.
