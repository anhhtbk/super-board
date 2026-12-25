---
title: Board đẩy nhánh bằng danh tính bot thế nào
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md, 11-onboard-cho-gitlab.md, 15-day-nhanh-len-gitlab-bang-token.md]
---

## Question

Dữ kiện: [Đẩy nhánh lên GitLab tự host bằng token hoạt động thế nào](15-day-nhanh-len-gitlab-bang-token.md). Token scope `api` là đủ; credential helper đọc file token chạy được khi đặt trong repo và worktree thừa hưởng. Nhưng cấu hình cấp repo cũng áp dụng cho checkout của người dùng, nên `git push` tay của họ sẽ mang danh bot.

Lane hiện gọi thẳng `git push -u origin loop/issue-N` (`super-build`, `super-qa`), `ui-refine-loop` và `git-sync` cũng push.

Cần chốt cho board GitLab:

- Đặt xác thực ở đâu để chỉ lane push bằng bot: cấu hình cấp repo, cấu hình riêng từng worktree (`git config --worktree`, chưa thử), biến môi trường của lượt chạy, hay một động từ push trong module forge.
- Ai ghi cấu hình đó, khi nào, và gỡ thế nào khi bỏ bot hoặc xóa board.
- `origin` là SSH: dùng `insteadOf` trong cùng phạm vi, hay bắt buộc remote HTTP.
- Board không dùng bot thì push bằng gì, và làm sao tránh lặng lẽ đẩy bằng sai danh tính.
- Tên và email tác giả commit của lane là bot hay người dùng.
- `git-sync` và `ui-refine-loop`, khi người dùng tự gọi, đẩy bằng danh tính nào.

## Resolution

Dev chốt qua hai vòng thảo luận, đồng ý toàn bộ đề xuất. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md).

**Cơ chế.** Hai động từ mới trong module forge: `change push` và `change prune` (xóa nhánh remote). Xác thực truyền theo từng lệnh bằng `git -c`, không ghi vào cấu hình nào, nên bỏ bot hay xóa board không phải gỡ gì và `git push` tay của người dùng vẫn là người dùng. Loại cấu hình cấp repo (đổi cả danh tính của người dùng), cấu hình từng worktree (nơi tạo worktree nào quên ghi là đẩy sai danh tính) và biến môi trường cho cả lượt chạy.

**Danh tính.**

| Việc | Danh tính |
|---|---|
| Lane và `ui-refine-loop` đẩy nhánh: `change push` | bot nếu có `bot_identity`, không thì xác thực git của người dùng |
| `cleanup-wt.py` xóa nhánh remote: `change prune` | như trên; lỗi thì giữ nhánh và bỏ qua |
| `git-sync`, tạo nhánh staging lúc onboard: `git push` thường | người dùng |
| `git fetch`, `ls-remote` của lane | người dùng; `run` kiểm một lần bằng `ls-remote` lúc khởi động, lỗi thì không chạy |
| Tác giả commit của lane | `user.name`, `user.email` của git, như hiện nay |

Có `bot_identity` mà file token thiếu hoặc sai: exit 66, không bao giờ lùi về tài khoản người dùng.

**`origin` là SSH.** Có bot thì `change push` chuyển sang HTTP(S) bằng `insteadOf` trong đúng lệnh đó, tới `gitlab.url` cộng `gitlab.project`; `origin` không bị sửa. Không có bot thì push qua SSH như thường. Instance tắt git qua HTTP thì không dùng bot được, `board inspect` báo lỗi. Không thêm SSH key cho bot.

**Thứ có thể lặng lẽ thắng token bot.** Luôn xóa helper có sẵn, bật `http.proactiveAuth=basic` và xóa `extraHeader` trong lệnh đó. Git quá cũ để có `proactiveAuth` thì chỉ dừng (exit 66) khi `.netrc` có host GitLab, kèm cách sửa.

**Giới hạn của `change push`.** Chỉ đẩy nhánh đang checkout trong worktree được truyền vào, lên nhánh cùng tên. Exit 64 khi detached HEAD, hoặc nhánh là `main`, `master`, nhánh mặc định hay `base_branch` của bất kỳ config nào. Không có cờ force. `change prune` từ chối cùng các nhánh đó. Module phải tự kiểm vì `guard-protected-push.py` chỉ đọc lệnh `git push`.

**Chặn agent gọi thẳng `git push`**, không thêm hook:

- Prose của lane chỉ dùng `change push`.
- Onboard cho board GitLab cấp rule cho `change push`, không cấp `Bash(git push:*)`. Người dùng đã tự cấp thì không gỡ, chỉ cảnh báo. Đổi lại, `/git-sync` có thể hỏi quyền khi push.
- Test quét code báo lỗi khi gọi `git push` ngoài module; ngoại lệ là `git-sync` và lệnh tạo nhánh staging.

**Lỗi.**

- Sai token: exit 66.
- Thiếu quyền, nhánh được bảo vệ, non-fast-forward: exit 69, không gửi lại; lane ghi lý do và đưa card sang Blocked.
- Mất kết nối: đọc SHA của nhánh trên remote. Trùng là thành công, khác thì gửi lại một lần, vẫn không rõ thì exit 79. Đây là ngoại lệ cho quy tắc không tự gửi lại lệnh ghi ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md), vì push cùng một commit hai lần không đổi kết quả.

### Hệ quả cho spec

- Danh sách động từ của module có thêm `change push` và `change prune`.
- Trên GitHub, hai động từ phát ra đúng lệnh `git push` hiện nay. `super-qa` hiện dùng cả `git push -u origin HEAD` lẫn `git push` trơn, nên phải ghim từng dạng trước khi chuyển.
- Token của bot chỉ cần scope `api`; khép lại điểm còn chờ ở [Luồng onboard cho board GitLab](11-onboard-cho-gitlab.md).
- Cần xác minh phiên bản git đầu tiên có `http.proactiveAuth`; 2.46 là theo trí nhớ, chưa kiểm.
- Test ở `tests/live/` phải push thật bằng `change push` và đọc danh tính từ sự kiện push.

### Đã thử

[Script thử](../assets/credential-probe.sh), git 2.54.0 trên macOS, `ls-remote` tới **server HTTP giả, không phải GitLab**, không push:

- Helper truyền bằng `git -c` thắng helper toàn cục, không ghi `.git/config`; `insteadOf` theo từng lệnh chạy được với remote SSH.
- `.netrc` thắng helper; thêm `http.proactiveAuth=basic` thì token bot thắng.
- `http.<url>.extraHeader` trong repo thắng cả hai; đặt nó thành rỗng trong lệnh thì token bot thắng.
- Cấu hình từng worktree chạy đúng phạm vi, nhưng cần `extensions.worktreeConfig` trong repo.

Push thật lên GitLab bằng helper đọc file token đã thử ở [Đẩy nhánh lên GitLab tự host bằng token hoạt động thế nào](15-day-nhanh-len-gitlab-bang-token.md), khi helper nằm trong cấu hình repo.

**Chưa thử:** push thật bằng đúng tổ hợp `git -c` ở trên, git cũ, Linux và Windows.
