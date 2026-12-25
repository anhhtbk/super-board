---
title: Đăng ảnh chụp vào merge request thế nào
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md, 17-board-push-bang-bot.md]
---

## Question

`ui-refine-loop` commit ảnh vào nhánh rồi `pr-shots.sh` in bảng Before | After với URL `https://github.com/<owner>/<repo>/raw/<sha>/…`, và từ chối remote khác. `super-qa` cũng commit ảnh bằng chứng để hiện trong comment.

Đã chốt ở [Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md): `ui-refine-loop` đẩy nhánh bằng `change push`.

Cần chốt cho board GitLab:

- Dùng URL raw theo SHA của ảnh đã commit, hay tải ảnh lên project (uploads) rồi chèn link. Ảnh có hiện với project private không; phải thử trên instance.
- URL do ai dựng: một động từ của module forge, hay `repo get` trả thêm gốc URL.
- `super-qa` và `ui-refine-loop` có dùng chung một cách không.

## Resolution

Dev chốt qua một vòng thảo luận, đồng ý toàn bộ đề xuất.

**Nguồn ảnh.** Ảnh đã commit, URL raw theo SHA, cho cả hai forge. Không upload lên project: ảnh upload không gắn với commit, đăng lại thì tạo bản trùng, và thêm một lệnh ghi lên forge.

**Ai dựng URL.** Động từ mới `repo raw-url --sha <sha> <path>...`, mỗi đường dẫn in ra một URL. Chạy offline, chỉ dùng config và git cục bộ.

| Forge | URL |
|---|---|
| GitHub | `https://github.com/<owner>/<repo>/raw/<sha>/<path>`, đúng chuỗi hiện nay |
| GitLab | `<gitlab.url>/<gitlab.project>/-/raw/<sha>/<path>` |

**Kiểm tra cục bộ.**

- SHA phải là commit có thật và file phải nằm trong commit đó, sai thì exit 64.
- SHA ngắn được đổi thành SHA đầy đủ; ký tự đặc biệt trong đường dẫn được mã hóa.
- Không kiểm commit đã push chưa, vì `pr-shots.sh` in bảng trước khi push. Prose giữ quy tắc push trước khi đăng.

**Repo không có config board.** `origin` là github.com thì chạy như hiện nay. Remote khác thì exit 66 và chỉ sang onboard; không đoán là GitLab.

**Phạm vi.** `super-qa`, `ui-refine-loop` và ảnh trong ticket bug dùng chung động từ này.

**Khác biệt chấp nhận.** Trên project private, Guest đọc được issue nhưng không thấy ảnh. Ghi vào danh sách khác biệt của GitLab, kèm cách sửa là cấp role Planner trở lên; role này cũng đọc được code nên người dùng tự quyết.

### Hệ quả cho spec

- Danh sách động từ của module có thêm `repo raw-url`.
- Sửa quy tắc trong `writing-standard.md` trước, rồi `run.md`, `ticket-format.md`, `SKILL.md` của `super-qa` và `ui-refine-loop`: thay URL mẫu `github.com/<OWNER>/…` bằng lời gọi động từ. Ví dụ đã điền sẵn (`acme/app`) giữ nguyên.
- `pr-shots.sh` bỏ phần tự phân tích remote và tự ghép URL. Test hiện có (`tests/test-ui-refine-loop-setup.sh`) phải xanh mà không sửa kỳ vọng.

### Đã thử trên instance

[Script thử](../assets/image-probe.py), [kết quả](../assets/image-probe-result.txt). Project private `sandbox/team/t18-images`, tải ảnh bằng phiên đăng nhập của user thường:

- URL raw: Planner và Reporter tải được; Guest và người ngoài nhận 404; chưa đăng nhập thì bị chuyển tới trang đăng nhập. Upload khác ở một điểm: Guest tải được.
- Sau squash merge và xóa nhánh nguồn, cả hai loại URL vẫn tải được.
- Dạng `/raw/<sha>/` không có `/-/` cũng chạy.
- `<img width>` trong bảng được giữ. Đường dẫn tương đối bị trỏ về nhánh `main`, nên không dùng được.

**Chưa thử:** nhìn bằng trình duyệt thật; ảnh còn mở được không sau khi GitLab dọn repo, nhất là commit của nhánh đã xóa mà chưa từng có merge request; ảnh trong email thông báo; instance dưới đường dẫn con.
