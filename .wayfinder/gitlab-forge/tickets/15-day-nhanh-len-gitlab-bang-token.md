---
title: Đẩy nhánh lên GitLab tự host bằng token hoạt động thế nào
label: wayfinder:task
status: closed
assignee: anhhtbk
blocked_by: []
---

## Question

Đã chốt ở [Luồng onboard cho board GitLab](11-onboard-cho-gitlab.md): token của bot nằm trong file riêng cho mỗi project, ngoài repo, và adapter truyền qua `GITLAB_TOKEN`; login `glab` của người dùng không đổi. Push phải dùng đúng token đó, không dùng token trong keyring. Cần thử thêm: gia hạn một token có làm chết token khác của cùng service account không.

Lane build của super-board đẩy nhánh lên forge rồi mở merge request. [Nghiên cứu `glab`](../research/02-glab-so-voi-gh.md) chưa thử được `git push`: hook bảo vệ của máy chặn lệnh này trong phiên agent, nên nhánh thử được tạo qua API commits. Việc này cần dev chạy tay rồi ghi lại kết quả.

Cần biết, trên instance thử (HTTP, cổng 8929, project trong nhóm lồng nhau):

- `git push` qua HTTP xác thực bằng gì: credential helper của `glab`, token trong URL, hay cách khác.
- Scope token nào đủ để đẩy nhánh (`write_repository` so với `api`), với PAT, project access token và service account.
- Cách cấu hình đó có ghi vào git config toàn cục của người dùng không, và có đặt được chỉ trong phạm vi repo không.
- Đẩy qua SSH với cổng khác 22 cần gì, và `glab` có nhận ra remote đó không.
- Worktree riêng cho từng card có thừa hưởng cấu hình xác thực không.

## Resolution

Dev chạy [script thử](../assets/push-probe.py) ngày 2026-12-26; [kết quả đầy đủ](../assets/push-probe-result.txt). Mọi phát biểu dưới đây **đã thử** trên CE 19.7.0, `glab` 1.141.0, git 2.54.0, project `sandbox/team/t15-push`, role Developer, trừ chỗ ghi khác. Danh tính đẩy được đọc từ sự kiện push của project.

**Scope.** `api` một mình đủ để push, với cả PAT, project access token và service account. `write_repository` một mình cũng push được nhưng gọi API bị 403. `read_api` cộng `read_repository` không push được. Vậy token của bot chỉ cần scope `api`.

**Cách xác thực qua HTTP.** Mật khẩu là token, username là gì cũng được.

| Cách | Kết quả |
|---|---|
| Credential helper đọc file token | được, đẩy bằng bot |
| `glab auth git-credential` kèm `GITLAB_TOKEN` và `GITLAB_HOST` | được, đẩy bằng bot |
| `glab auth git-credential` không có `GITLAB_TOKEN` | được, nhưng **lặng lẽ đẩy bằng login của người dùng** (`root`) |
| Token trong URL | được; không nên dùng vì token lộ trong tham số lệnh hoặc `.git/config` |
| Không có helper | exit 128, "could not read Username" (với `GIT_TERMINAL_PROMPT=0`) |

**Phạm vi cấu hình.** `credential.<url>.helper` đặt được chỉ trong repo: một giá trị rỗng để bỏ helper có sẵn (như `osxkeychain`), rồi helper đọc file token. `git push -u origin <nhánh>` như lane đang dùng chạy được, token không nằm trong `.git/config`, git config toàn cục không đổi, keychain không có mục mới. Ngược lại, `glab auth login --setup-git-credential-helper` ghi vào git config **toàn cục**.

**Worktree.** Thừa hưởng cấu hình của repo, push được bằng bot.

**SSH cổng 2224.** Danh tính đi theo SSH key, không theo token. Bot tự thêm key được qua `POST /user/keys` (201) và push được. Cách không cần key: `url.<http>.insteadOf` trong repo làm remote SSH đi qua HTTP bằng token của bot; `remote.<tên>.url` giữ nguyên, nhưng `git remote get-url` trả về URL HTTP. `glab` không tự nhận ra remote SSH khác cổng ([nghiên cứu `glab`](../research/02-glab-so-voi-gh.md)).

**Gia hạn token.** Gia hạn token A không làm chết token B của cùng service account. Dùng lại A cũ để gia hạn thì bị 401 **và A mới cũng bị thu hồi**, B vẫn sống. Vậy `auth renew` phải ghi token mới ra đĩa ngay và không bao giờ gửi lại bằng token cũ.

**Lỗi để phân loại.**

- Token sai: exit 128, "HTTP Basic: Access denied".
- Thiếu scope: exit 128, "You are not allowed to upload code", 403.
- Đẩy vào nhánh được bảo vệ bằng Developer: exit 1, "You are not allowed to push code to protected branches".

**Chưa thử:** HTTPS với CA nội bộ, token hết hạn tự nhiên, cổng merge chạy bằng token từ file (chỉ thử `glab api user`: ra đúng bot), git trên Linux và Windows.

Việc chọn cách nào cho board là quyết định riêng: [Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md).
