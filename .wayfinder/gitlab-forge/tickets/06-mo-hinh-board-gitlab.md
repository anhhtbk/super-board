---
title: Mô hình board trên GitLab: cột, chuyển cột và trạng thái Done
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [01-kha-nang-gitlab-ce-free.md]
---

## Question

Dữ kiện: [bảng đối chiếu khả năng tier Free](../research/01-kha-nang-gitlab-ce-free.md). Đáng chú ý: Free không có trường Status; label `status::x` tạo được nhưng CE không ép loại trừ; issue đóng do merge vẫn giữ label cột cũ.

Board của super-board là một GitHub Project với một field Status gồm 7 cột: Backlog, Ready, Building, QA, Review, Blocked, Done. Trên GitLab tier Free, board biểu diễn thế nào? Đã chốt: board ở cấp project, một board cho một project.

- Cột là gì: label, và nếu vậy thì tên label ra sao.
- Chuyển cột có nguyên tử không (gỡ label cũ, gắn label mới), và nếu hai agent cùng chuyển thì sao.
- Done ứng với issue đóng, với một label, hay cả hai. Backlog ứng với list Open hay một label.
- Card không có label cột nào được hiểu là gì.
- Có cần tạo issue board trong UI GitLab để người nhìn thấy, hay label là đủ.
- Nhãn định tuyến `qa`, `bug`, `feature` có va chạm với label cột không.

## Resolution

Dev chốt qua hai vòng thảo luận. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md). Trên GitLab, label của issue là nguồn sự thật duy nhất về cột; issue board chỉ để xem và kéo thả.

**Cột là label.** Sáu cột mở là `status::backlog`, `status::ready`, `status::building`, `status::qa`, `status::review`, `status::blocked`; thêm `status::done` cho card đã xong. Tên cố định, viết thường, không cấu hình được. `status::khác` của người dùng bị bỏ qua. Adapter không trả label cột trong `labels`, nên `qa`, `bug`, `feature` chỉ còn nghĩa định tuyến.

**Đọc cột của một issue:**

| Issue | Label cột | Kết quả |
|---|---|---|
| Mở | không có | Không nằm trên board (exit 3) |
| Mở | một trong sáu cột mở | Cột đó |
| Mở | `status::done` | Backlog, kèm cảnh báo |
| Đóng | bất kỳ, kể cả label cũ như `status::review` | Done |
| Đóng | không có | Không nằm trên board (exit 3) |
| Mở | từ hai trở lên | Label được gắn sau cùng, rồi áp các dòng trên |

**Chuyển cột.** Một request `PUT` duy nhất, gắn label mới và gỡ các label cột còn lại. Không được để label mới nằm trong danh sách gỡ: GitLab sẽ gỡ luôn nó.

- `card add` gắn label cột đầu tiên cho issue chưa ở trên board.
- `card move N Done` gắn `status::done` và đóng issue trong cùng request.
- Chuyển một card đã đóng sang cột khác Done: từ chối với lỗi rõ ràng, không tự mở lại issue. Lý do: agent chạy chậm không được làm sống lại card vừa merge.
- Project thiếu label cột: báo lỗi exit 3. Chỉ `board setup` được tạo label, vì GitLab tự tạo label gõ sai mà không báo.

**Hai agent cùng chuyển.** Không nguyên tử giữa hai request. Lệnh chuyển đọc lại sau khi ghi; nếu còn nhiều label cột thì giữ label gắn sau cùng và gỡ phần thừa. Lệnh đọc chỉ tính ra cột đúng, không ghi. "Sau cùng" xếp theo ID trong `resource_label_events`, không theo `created_at`.

**Card bị bỏ có chủ đích.** Label `dropped`, gắn trong cùng request đóng issue, chỉ có nghĩa khi issue đang đóng. Adapter đọc thành `stateReason: NOT_PLANNED`; không có label thì `null`.

**Issue board.** `board setup` tạo một board với sáu list theo label (Backlog đến Blocked); list Closed có sẵn chính là Done. super-board không đọc board này để biết cột, nên người dùng sửa hay xóa cũng không ảnh hưởng lượt chạy.

**Thứ tự card** trong cột theo `relative_position`, tức thứ tự kéo thả.

**Khác biệt cần ghi vào tài liệu:** thứ tự kéo thả dùng chung cho mọi board trong project; board chỉ chứa issue, merge request mang label cột bị bỏ qua.

### Đã thử trên instance (CE 19.7.0, project `sandbox/team/t06-board`)

- Hai `PUT` đồng thời sang hai cột, mỗi lệnh gỡ sáu label kia: 19/20 lần để lại hai label.
- Trong sáu lần chạy đua xem kỹ, một lần `created_at` ngược thứ tự với ID sự kiện.
- `add_labels` với tên chưa có tạo label mới; `Status::QA` và `status::qa` là hai label khác nhau.
- Đóng kèm đổi label, và mở lại kèm đổi label, đều chạy trong một request.
- GraphQL `issues(or: {labelNames: [...]}, sort: RELATIVE_POSITION_ASC)` trả cả issue mở lẫn đóng trong một truy vấn. Mới thử với bốn card, chưa thử phân trang.
