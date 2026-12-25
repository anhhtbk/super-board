---
title: Khóa nhận việc khi GitLab chỉ có một assignee
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [04-danh-tinh-bot-tren-ce.md]
---

## Question

Đã chốt ở [Mô hình board trên GitLab: cột, chuyển cột và trạng thái Done](06-mo-hinh-board-gitlab.md): chuyển cột không nguyên tử giữa hai agent (19/20 lần chạy đua để lại hai label), label gắn sau cùng thắng. Quy tắc đó chỉ sửa cột, không ngăn hai agent cùng nhận một card; việc ngăn thuộc ticket này.

super-board dùng assignee của issue làm khóa nhận việc (`super-board-run.sh:223,300,403,482,552`, `run-workflow.md:240-245`). [Nghiên cứu khả năng tier Free](../research/01-kha-nang-gitlab-ce-free.md) cho thấy trên GitLab CE một issue chỉ có một assignee và lời gán mới ghi đè lặng lẽ lời gán cũ, nên hai agent cùng nhận một card thì người ghi sau thắng mà không ai biết.

Dữ kiện thêm từ [nghiên cứu danh tính bot](../research/04-danh-tinh-bot-tren-ce.md), đã thử trên instance: GraphQL `issueSetAssignees` với `APPEND` không ghi đè người đang giữ, nhưng hai `APPEND` đồng thời để lại hai assignee (24 trên 25 lần); `glab issue update --assignee +user` báo thành công dù không đổi gì.

Cần chốt:

- Khóa nhận việc trên GitLab là gì: assignee kèm đọc lại để xác nhận, một label, một note, hay cơ chế khác.
- Cách phát hiện và xử lý khi hai agent cùng nhận một card.
- Card mà người dùng đã tự gán cho mình trước khi board chạy thì hiểu thế nào (trên GitHub có thể thêm bot làm assignee thứ hai).
- Nhả khóa khi lượt chạy dừng hoặc hỏng (`super-board-stop.sh:123`).
- Khóa này có dùng chung một cơ chế với việc chuyển cột không.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md).

**Khóa là assignee kèm đọc lại**, trong động từ `issue claim`:

1. Đọc trước: đã có bất kỳ assignee nào, kể cả chính mình, thì thua.
2. Gán bằng GraphQL `issueSetAssignees` với `APPEND`, không bao giờ dùng `PUT assignee_ids`. Không tin response, đọc lại.
3. Chỉ thắng khi danh sách đúng bằng `[mình]`. Có thêm người khác thì gỡ mình và thua.

Thua là chuyện bình thường: exit **11**, không ghi file dừng, card chờ đợt sau. Cả hai cùng thua cũng vậy.

**Không rõ kết quả** (HTTP 500, mất kết nối sau khi gán): coi là thua và **không gỡ assignee**, vì đó có thể là claim của bên thắng. Đây là ngoại lệ cho quy tắc "không rõ thì exit 79" ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md). Claim sót lại do bước dọn khi khởi động xử lý.

**Tách khỏi chuyển cột.** Claim trước, chuyển cột sau; hai cơ chế độc lập.

**Một board chỉ chạy ở một nơi tại một thời điểm**, ghi rõ trong tài liệu. Assignee không phân biệt được hai máy dùng cùng một bot, và bước dọn khi khởi động gỡ cả claim máy kia đang dùng; GitHub hiện cũng vậy. Loại phương án khóa liên máy bằng note: cần thêm nhịp báo sống và cách dọn khóa chết.

**Card người dùng tự gán.** Card có assignee thì board không đụng tới; muốn giao cho board thì bỏ gán. Đầu lượt chạy in số card bị bỏ qua vì lý do này. Đây cũng là hành vi hiện có trên GitHub (`super-board-wave-plan.sh:151`), khác với điều phần câu hỏi nêu.

**Chỉ bot mới claim.** Chạy bằng tài khoản cá nhân thì để trống `bot_identity`: không claim, không dọn, chỉ được chạy một orchestrator. Lý do: bước dọn không phân biệt được card người dùng tự nhận với claim sót lại.

**Người dùng gán card cho mình khi agent đang làm.** Bot bị đẩy ra nhưng đợt hiện tại vẫn chạy nốt, có thể gồm cả merge nếu policy cho phép. Từ đợt sau card bị bỏ qua. Muốn dừng ngay thì dùng `super-board stop`. `change merge` không kiểm tra claim.

**Nhả khóa.** `issue release` dùng `REMOVE` với đúng tên bot, nên không gỡ người khác và chạy lại vô hại. Gọi ở ba chỗ:

- Cuối đợt, cho mọi card, kể cả card đã đóng.
- `super-board stop`, với `--best-effort`.
- Bước dọn khi khởi động.

Lượt chạy dừng vì exit 79 thì giữ nguyên claim.

### Hệ quả cho spec

- Exit 11 là mã mới của module forge, phải có trong tài liệu và bộ test.
- Trên GitLab, onboard để trống `bot_identity` khi không dùng bot; `run` chỉ so `GET /user` khi khóa này có giá trị. Bổ sung cho [Luồng onboard cho board GitLab](11-onboard-cho-gitlab.md).
- Lệnh `gh` của đường GitHub không đổi. `super-board-run.sh` hiện gán mà không đọc lại, còn `run-workflow.md` có đọc lại; khi chuyển sang `issue claim` phải giữ đúng từng chuỗi lệnh.
- `run.md:612` nói gán assignee là nguyên tử và báo 422 khi trùng, trái với `run-workflow.md:242`. Cần sửa khi viết lại prose.

### Đã thử trên instance (CE 19.7.0, project `sandbox/team/t14-claim`)

Giao thức thử gồm bước 2 và 3; bước đọc trước chưa có trong phép thử.

- Hai tài khoản khác nhau, 80 lần đua (40 lần cùng lúc, 40 lần lệch ngẫu nhiên tới 300 ms): không lần nào cả hai thắng; 39 lần một bên thắng, 41 lần cả hai thua và issue trống assignee.
- Cùng một bot ở hai luồng, 20 lần: 3 lần cả hai cùng thắng, 17 lần một bên thắng và bên kia nhận HTTP 500.
- Người dùng `PUT` đè lên bot, rồi bot `REMOVE` chính mình: assignee của người dùng còn nguyên.
- `APPEND` lên issue đã có người nhận: không đổi gì. Đóng issue: assignee còn nguyên.
- Còn lại trên instance: project `t14-claim`, service account `t14-claim-bot`, user `t04-regular-bot` là member. Token thử đã thu hồi.
