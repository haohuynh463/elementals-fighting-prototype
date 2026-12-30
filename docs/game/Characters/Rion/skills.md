# Rion — “Lõi Đỏ”

**Trạng thái:** Bộ kỹ năng đã chốt ngày 26/12/2026. Các số cân bằng chưa liệt kê trong tài liệu này vẫn chưa chốt.

**Vai trò:** Đấu sĩ giáp máy tầm gần, cơ động, sát thương chính từ đánh thường, phải áp sát liên tục và quản lý Quá tải.

## Nội tại — Quá Tải

- Thanh Quá tải từ 0–100% ở trạng thái bình thường.
- Quá tải càng cao, sát thương Rion gây ra và nhận vào càng lớn.
- Lượng giáp ảo Rion nhận được từ mọi nguồn tăng theo % Quá tải hiện có.
- Không có hiệu ứng thiêu đốt.
- Đánh thường không tăng Quá tải; đánh hụt không giữ Quá tải.
- Khi ngừng nhận thêm Quá tải trong một thời gian ngắn, Quá tải giảm dần.
- Ở trạng thái bình thường, Quá tải đạt 100% khiến Rion vào **Quá Nhiệt trong 5 giây**, không thể hành động.
- **Quá Nhiệt** là trạng thái độc nhất của Rion. Trong Quá Nhiệt, % Quá tải giảm nhanh hơn bình thường.
- Quá Nhiệt chỉ có thể kết thúc bằng hai cách:
  1. Sau khi tắt Chiêu 3: chờ Quá tải giảm xuống dưới 100%, nhưng tổng thời gian Quá Nhiệt tối thiểu là 5 giây.
  2. Ở trạng thái bình thường: chờ đủ 5 giây.
- Ngoài hai cách trên, Quá Nhiệt không thể bị giải trừ.

## Đánh thường — Chuỗi Quyền Năng Lượng

1. Jab tay phải.
2. Jab tay trái.
3. Cross tay phải, đẩy lùi kẻ địch trong thoáng chốc.
4. Chưởng laser tay trái, xuyên qua kẻ địch và gây tê liệt 0,25 giây.

Ba đòn đầu là nguồn sát thương chính. Đòn laser thứ tư là ngoại lệ bảo hiểm tầm xa duy nhất, dùng để bắt mục tiêu bỏ chạy và giữ chân chúng để Rion tiếp tục áp sát.

Laser aim kẻ địch ở phía trước, ưu tiên nhân vật có % máu thấp nhất, khóa hướng khi bắn, xuyên qua kẻ địch nhưng bị địa hình chặn.

## Chiêu 1 — Động Cơ Lơ Lửng

- Chiêu bật/tắt; Rion lơ lửng sát mặt đất, không bay tự do.
- Không giới hạn thời gian; chỉ kết thúc khi tái kích hoạt để tắt hoặc Quá tải đạt 100% ở trạng thái bình thường.
- Trong lúc lơ lửng, Quá tải tăng liên tục.
- % Quá tải càng cao, tốc độ di chuyển của Rion và tầm áp sát của đánh thường cận chiến càng lớn.
- Mỗi đòn đánh thường cận chiến lướt áp sát kẻ địch gần nhất ở phía trước.
- Đòn laser thứ tư không áp sát, bắn từ vị trí hiện tại.

## Chiêu 2 — Khiên Tự Sửa Chữa

- Khi kích hoạt, gây sát thương và đẩy lùi thoáng chốc mọi kẻ địch ở gần.
- Tạo khiên năng lượng hình tròn, nhận giáp ảo **chỉ scale theo ATK**.
- Trong lúc khiên còn tồn tại, tăng tốc độ đánh cộng hưởng theo % Quá tải hiện có.
- Giáp ảo liên tục chuyển hóa thành lượng hồi phục, kể cả khi Chiêu 3 đang bật. Ở trạng thái bình thường lượng hồi phục này tăng HP; trong Chiêu 3 lượng hồi phục này lại chuyển thành giáp ảo nên HP không tăng.
- Tốc độ chuyển hóa tỉ lệ thuận với % Quá tải.
- Nếu HP đã đầy, Chiêu 2 không chuyển giáp ảo thành HP ở cả trạng thái bình thường lẫn Chiêu 3.
- Hồi chiêu bắt đầu tính ngay sau khi kích hoạt.
- Có thể thi triển tiếp khi khiên cũ còn tồn tại để cộng dồn giáp ảo; giới hạn giáp ảo tối đa ở trạng thái bình thường và Chiêu 3 khác nhau.
- Mỗi đòn đánh thường trúng kẻ địch giảm 0,25 giây hồi Chiêu 2 ở cả hai trạng thái, tính theo từng đòn, không nhân theo số kẻ địch trúng.
- Khiên biến mất khi giáp ảo bị tiêu hao hết, hoặc tự tan sau thời lượng cố định **8 giây (draft/tunable, Hào chốt 15:44 30/12/2026)** kể cả HP đầy + Quá Tải 0%; hết giờ xóa giáp ảo còn lại + tăng tốc đánh và chạy `skill2_disappear`. Cast lại cộng dồn giáp ảo và làm mới thời lượng.

## Chiêu 3 — Phá Giới Hạn Lõi

- Chiêu bật/tắt, xóa giới hạn 100% Quá tải.
- Khi bật, % Quá tải tự tăng liên tục theo thời gian.
- Đánh thường đổi thành combo hai đòn lặp lại:
  1. Cross tay phải kèm phản lực khuỷu tay, đẩy lùi nhẹ.
  2. Cross tay trái kèm phản lực khuỷu tay, đẩy lùi nhẹ.
- Mức đẩy lùi tăng dần theo % Quá tải.
- Không còn đòn laser bảo hiểm; Rion buộc phải áp sát liên tục.
- Nếu Chiêu 1 đang bật, mỗi cú Cross vẫn lướt áp sát mục tiêu.
- Quá tải vượt 100% vẫn tiếp tục tăng sát thương gây ra và nhận vào.
- Từ 100% Quá tải trở lên, Rion liên tục bị rút HP xuyên giáp ảo. Lượng rút HP cơ bản là một số cố định, nhưng lượng HP thực tế bị rút lớn dần do nội tại Quá tải làm tăng sát thương Rion nhận vào. Rion có thể tự chết nếu không tắt Chiêu 3 kịp.
- Trong lúc Chiêu 3 bật, Rion không thể nhận hồi phục; toàn bộ lượng hồi phục nhận được chuyển thành giáp ảo, kể cả lượng hồi phục do Chiêu 2 chuyển hóa từ giáp ảo, nên Chiêu 2 không làm HP tăng trong Chiêu 3.
- Chỉ khi tái kích hoạt Chiêu 3 lúc Quá tải **trên 100%**, Rion mới bắn chùm năng lượng hủy diệt từ lõi ngực, scale theo ATK + % Quá tải hiện có, đồng thời kết thúc Chiêu 3.
- Tái kích hoạt ở mức từ 100% trở xuống chỉ tắt Chiêu 3, không bắn chùm năng lượng.
- Chùm năng lượng aim như laser đánh thường, ưu tiên nhân vật phía trước có % máu thấp nhất, khóa hướng khi bắn, xuyên qua kẻ địch và **không bị địa hình chặn**.
- Nếu Chiêu 3 kết thúc khi Quá tải từ 100% trở lên, Rion vào **Quá Nhiệt**, không thể hành động cho tới khi Quá tải giảm xuống dưới 100% và tổng thời gian Quá Nhiệt đạt tối thiểu 5 giây.
- Sau khi Chiêu 3 tắt, hiệu ứng rút HP không thể đưa HP của Rion xuống dưới 1.

## Hiệu ứng hình ảnh Quá tải

- Ở 0% Quá tải, các viền/đường mạch xanh trên giáp tắt hẳn. Khi Quá tải tăng, hiệu ứng điện xanh cyan chạy theo các đường mạch sẵn có trên giáp và lõi ngực sáng dần. Từ mức cao, hiệu ứng không chỉ nằm trên người mà bộc phát ra xung quanh thành cung điện phân nhánh, mảnh năng lượng bay ra và vệt xung kích cong; không dùng vòng tròn dưới chân, không phủ hào quang dày đặc che nhân vật. Càng vượt 100% khi Chiêu 3 bật càng đặc sắc/mãnh liệt.
- Hiệu ứng Quá tải 0–99% chia bốn khoảng: 0–25%, 25–50%, 50–75%, 75–99%. Trong mỗi khoảng, hiệu ứng xuất hiện/mãnh liệt dần theo % Quá tải tăng, không đổi ngay tại mốc.
- Khi bật Chiêu 3, hình dạng và hiệu ứng của Rion được sáng tạo tự do, được thêm thắt và tạo chi tiết mới không có sẵn, giới hạn duy nhất là không lan man khỏi concept nhân vật đấu sĩ giáp máy phản lực/điện từ/Quá tải; bỏ chi tiết cánh. Hướng hiện tại: bám hình tượng Rion gốc và tham khảo bố cục ảnh Hào gửi gồm hai tay giống nhau hoàn toàn về cấu trúc và kích thước, đều là găng máy đập/đấm khổng lồ giống mẫu hơn, không phải pháo bắn: mỗi tay gồm đúng 2 hình trụ đục/đặc tròn lớn xếp chồng, thân trụ cong tròn rõ, không thành khối hộp vuông, mặt trước là mặt đập phẳng kín nặng như đầu búa, không miệng rỗng/nòng pháo, chỉ có khe sáng xanh và lõi sáng nhỏ trên mặt đập/khớp nối, nối cẳng tay cơ khí bạc đỏ nhiều lớp piston nén lực; animation/VFX phải thể hiện rõ độ nặng nề và nghiền nát của từng đấm bằng trọng lượng thân đổ theo đòn, vai/hông xoay, chân trụ ghì đất, piston/giáp vai chịu lực, mặt đất nứt vỡ/lõm sâu, đá vụn bật lên, bụi/khói xanh cuộn khi đập trúng; bốn tấm giáp dài nhọn dựng sau lưng như vây động cơ có điểm sáng xanh, khói xanh cuộn quanh chân và điện xanh quanh hai găng. Phải nguyên bản hoá rõ để giảm rủi ro bản quyền/hệ thống chặn: mặt nạ vàng dài, lõi kim cương xanh, hoa văn giáp đỏ vàng riêng, vây lưng là tấm giáp tách từ giáp gốc xếp lệch nhau. Ngoại hình thay đổi rõ nhưng không khác quá nhiều so với giáp gốc, biến đổi truy vết được và giữ chất đấu sĩ cận chiến đấm điên cuồng; giáp mở khe thoát khí nóng, một số tấm nhỏ lơ lửng sát vai/cẳng tay giữ bằng điện từ, tia điện phân nhánh bùng nổ nối các khe/tấm giáp. Không dùng thiết kế cụm ống xả, không dùng slash/vệt chém cong, luồng phản lực phải thoát từ các khe giáp thật, không phun từ hư không, không dùng ảnh/mức hiệu ứng thứ năm của Quá tải thường. Quá Nhiệt vẫn giữ hệ điện xanh nhưng chập chờn, kèm khe giáp đỏ cam và khói mỏng.

## Giới hạn chung của game

- Game có cap chung cho tốc độ di chuyển và tốc độ đánh áp dụng cho mọi nhân vật. Các hiệu ứng tăng tốc của Rion theo % Quá tải vẫn tăng kể cả khi Quá tải vượt 100%, nhưng tốc độ di chuyển và tốc độ đánh thực tế không vượt cap chung. Số cap chưa chốt.

## Số cân bằng chưa chốt

Tốc độ tăng/giảm Quá tải, hệ số tăng sát thương gây ra/nhận vào, hệ số tăng giáp ảo nhận được, tốc độ di chuyển, tầm áp sát, hồi chiêu, lượng giáp ảo, giới hạn giáp ảo từng trạng thái, tốc độ chuyển hóa giáp ảo thành HP, tốc độ đánh cộng hưởng, lượng rút HP cơ bản và sát thương chùm năng lượng.

## Map điều khiển prototype v2 (30/12/2026)

Bản tích hợp prototype v2 (branch `lead/rion-integration-v2`) map bộ kỹ năng
đã chốt ở trên vào khung điều khiển hiện hành; mọi số dùng trong bản này là
draft, xem [balance.md](balance.md):

- **J (ĐÁNH):** combo 4 — Jab phải → Jab trái → Cross phải (đẩy lùi thoáng
  chốc) → laser trái xuyên thấu, tê liệt 0,25s.
- **K (SKILL 1):** bật/tắt Chiêu 1 lơ lửng (hover); đòn cận chiến lướt áp
  sát, laser đòn 4 không áp sát.
- **L (SKILL 2):** Chiêu 2 khiên giáp ảo + xung đẩy kẻ địch gần.
- **U (TUYỆT CHIÊU):** bật/tắt Chiêu 3 phá trần Quá Tải (combo 2 Cross phản
  lực); tái kích hoạt khi Quá Tải >100% bắn chùm lõi ngực rồi tắt; kết thúc
  ở ≥100% vào Quá Nhiệt tối thiểu 5s.
- **CPU Rion:** AI cơ bản tiến/đánh/hover/khiên/Chiêu 3 theo khoảng cách +
  % Quá Tải (prototype, chưa cân bằng).
- VFX Quá Tải prototype dùng hệ **điện đỏ** theo hướng hình tượng giáp đen
  duyệt 30/12/2026 (thay điện cyan trong mô tả gốc ở trên); 4 khoảng
  0–25/25–50/50–75/75–99%, tăng dần liên tục, 0% tắt hẳn, không vòng dưới
  chân.
