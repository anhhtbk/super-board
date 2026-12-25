---
title: Cơ chế bảo vệ quota trên GitLab
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md]
---

## Question

Đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md): nội dung quota riêng của từng forge nằm ở `references/forge/<forge>.md`, prose chung không nhắc.

Đã chốt ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md): module forge là nơi thử lại, không phải nơi gọi. Còn mở: thời gian chờ khi gặp `429`, và `run resume`, vì bản GitHub kiểm `api rate_limit` trước khi xóa file dừng còn GitLab không có endpoint này.

Trên GitHub, super-board tự bảo vệ hạn mức 5000 mỗi giờ: `super-board-gh-guard.sh` kiểm trước mỗi loạt lời gọi, `super-board-throttle.sh` giãn nhịp, agent con bị trần 50 lời gọi, và mỗi PR ghi dòng `gh-quota-on-exit`. [Nghiên cứu giới hạn tốc độ](../research/03-gioi-han-toc-do-gitlab.md) cho thấy GitLab CE mặc định không có quota theo giờ, không có endpoint hay header báo hạn mức còn lại, và chỉ chặn theo hành động mỗi phút bằng `429` kèm `Retry-After`.

Cần chốt cho board GitLab:

- Kiểm tra trước (`sb_gh_guard_check`) biến thành gì khi không có con số hạn mức để đọc: bỏ qua, hay một bộ đếm cục bộ.
- Phản ứng với `429`: ai thử lại (lớp forge hay nơi gọi), chờ bao lâu, khi nào thì dừng cả lượt chạy (tương đương exit 79).
- Xử lý instance mà admin đã bật throttle và có header `RateLimit-*`.
- Trần lời gọi của agent con và dòng `gh-quota-on-exit` trên merge request: giữ, đổi nội dung, hay bỏ.
- Có cần đo lại bằng token không phải admin trước khi chốt con số không (trần GraphQL và một số giới hạn khác nhau giữa admin và user thường).

## Resolution

Dev chốt trong một vòng thảo luận. GitLab không có hạn mức để đọc trước, nên bản GitLab chỉ phản ứng với `429`; đường GitHub không đổi.

**Gặp `429`.** Module forge chờ rồi gửi lại **một lần**, cho cả đọc lẫn ghi:

- Chờ theo `Retry-After` (thiếu thì 60 giây), cộng vài giây ngẫu nhiên để các lane không thức cùng lúc.
- Lần chờ này không tính vào ba lần thử của lệnh đọc.
- Gửi lại lệnh ghi không trái luật "không tự gửi lại khi chưa rõ kết quả" của [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md): `429` là lời từ chối rõ ràng, chưa có gì được ghi.
- `--best-effort` không chờ, trả mã lỗi ngay.
- Nhận diện bằng status 429, hoặc chuỗi `rate limited by <tên>` trong stderr của `glab`; mã thoát 1 của `glab` không đủ để phân biệt.

**Dừng lượt chạy.** Ghi file dừng và exit 79 khi gửi lại vẫn bị `429`, hoặc khi `Retry-After` trên 90 giây (không chờ). File dừng ghi thêm tên giới hạn và thời điểm thử lại được. Orchestrator không tự chờ rồi chạy tiếp; chỉ người dùng xóa file dừng bằng `run resume`. Cái giá đã chấp nhận: lượt chạy qua đêm nằm chờ tới khi có người. Thông báo nêu tên giới hạn và hai cách sửa: nhờ admin thêm bot vào allowlist, hoặc tự hạ `max_workers`.

**Kiểm tra trước.** Động từ mới `run guard`: trên GitHub làm đúng việc của `sb_gh_guard_check`; trên GitLab chỉ xét file dừng, không gọi mạng, không có bộ đếm cục bộ. Header `RateLimit-*` bị bỏ qua kể cả khi admin bật throttle, vì nó không báo các giới hạn theo hành động.

**`max_workers`.** Không tự giảm trên GitLab: giới hạn mặc định tự hết sau một phút, ghi hẹp vĩnh viễn vào config là quá tay. `super-board-throttle.sh` trên board GitLab trả `hit: false` và không sửa config.

**Trần lời gọi và dòng quota.**

- Trần 50 của agent con giữ cho cả hai forge, viết là "50 lời gọi forge".
- Trần 150 của worker không mang sang GitLab. Hiện không script nào gọi `sb_gh_budget_spend`, nên trần này chỉ có trong tài liệu.
- Động từ mới `run quota`, worker chép nguyên đầu ra: GitHub in dòng `gh-quota-on-exit` như hiện nay, GitLab không in gì nên merge request không có dòng này.

**`run resume` trên GitLab.** Tùy lý do dừng:

| Lý do | Kiểm gì trước khi xóa file dừng |
|---|---|
| `429` | Chưa tới thời điểm thử lại thì từ chối và báo giờ. Tới giờ thì chạy lại lệnh đọc đã hỏng; nếu lệnh hỏng là lệnh ghi thì chỉ gọi `GET /user`, không cần đối chiếu tay |
| Đọc lỗi khác | Chạy lại lệnh đọc đó, bỏ bước quota |
| Ghi không rõ kết quả | Vẫn đối chiếu tay, như GitHub |

**Hệ quả cho code.** `super-board-gh-guard.sh` và `super-board-throttle.sh` là phần ruột của đường GitHub, nên ngoại lệ của chúng trong test quét là lâu dài, không còn "chờ ticket quota". Hai động từ mới vào `help --lane` và allowlist theo quy tắc ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md).

### Đã thử trên instance (CE 19.7.0, project `sandbox/team/t13-quota`, bot Developer)

- 330 lời gọi tạo note trong 30 giây: 300 trả 201 và lưu đủ, 30 trả `429` và không note nào được lưu. `Retry-After: 60`, `Ratelimit-Name: notes_create`.
- Search: 30 lượt được nhận, lượt 31 đến 33 trả `429`. Con số cho bot giống `root`.
- `glab issue note`, `glab issue list --search` và `glab api` không tự thử lại: thoát mã 1 sau dưới 1 giây.
- Đọc issue vẫn trả 200 trong lúc note bị chặn.
- Trần độ phức tạp GraphQL của bot là 250 (`root` là 300), nên query phải thử bằng bot. Bot đọc `application/settings` bị 403.

### Chưa thử

- Throttle tầng HTTP khi admin bật (`429` với body `Retry later`, `Retry-After` dài): chỉ theo tài liệu.
- `429` khi tạo issue hoặc merge request: suy ra từ hành vi của note.
- Ngưỡng 90 giây dựa trên giả định lệnh Bash của agent mặc định bị cắt sau khoảng 2 phút; cần kiểm lại khi viết code, cho từng host.

### Bổ sung từ [super-collect trên GitLab](16-super-collect-tren-gitlab.md) (đã thử bằng `root`, CE 19.7.0)

`search` qua GraphQL trên `project.mergeRequests` cũng bị giới hạn khoảng 30 lần mỗi phút. Khi bị chặn, response có HTTP status 200, không có header `Retry-After`, `glab` thoát mã 1, và lỗi là `This endpoint has been requested with the search argument too many times. Try again later.` Thân lỗi có `extensions: {error_type: "rate_limited", limit: "search_rate_limit", retry_after_seconds: 60}`. Vậy với GraphQL, adapter nhận diện bằng `error_type`, lấy tên giới hạn từ `limit` và thời gian chờ từ `retry_after_seconds`; không dựa vào HTTP status hay chuỗi lỗi.
