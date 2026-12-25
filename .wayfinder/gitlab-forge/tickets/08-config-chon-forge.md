---
title: Config chọn forge và định danh project
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md]
---

## Question

Đã chốt ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md): một module `super-board-forge.py` chọn adapter theo config. Vài nơi gọi hiện không nhận config (`super-board-pr-body.sh`, `cleanup-wt.py`), nên ticket này cũng phải chốt module tìm config bằng cách nào khi không được truyền, và làm gì khi không tìm thấy.

Dữ kiện từ [nghiên cứu `glab`](../research/02-glab-so-voi-gh.md), đã thử trên instance: `GITLAB_HOST=http://...` vẫn gọi HTTPS, cần `GLAB_API_PROTOCOL=http`; `glab api --hostname` không nhận cổng; remote SSH khác cổng không khớp host; placeholder `:namespace/:repo` trả 404 với nhóm lồng nhau, phải dùng `:fullpath`. Nghiên cứu đề xuất config lưu thẳng host và đường dẫn project thay vì suy từ remote.

Config của board (`.claude/super-board/configs/<slug>.json`) hiện có `project: {owner, title, number}` và `repo.remote` là URL GitHub; 8 script phân tích remote bằng regex `github.com` và hai script chỉ nhận `owner/name`.

Cần chốt:

- Khóa nào chọn forge, giá trị nào, mặc định khi thiếu (config cũ phải tiếp tục chạy GitHub).
- Suy ra forge từ remote hay bắt buộc ghi rõ; xử lý hostname tự đặt, cổng lạ và HTTP.
- Định danh project GitLab trong config: đường dẫn đầy đủ có nhóm lồng nhau, ID số, hay cả hai.
- Khóa `project` của GitHub biến thành gì bên GitLab.
- `migrate-config` và `check` của `super-board-setup.py` xử lý config cũ thế nào.
- Một chỗ duy nhất phân tích remote thay cho 8 regex.

## Resolution

Dev chốt cả bảy điểm trong một vòng thảo luận.

**Chọn forge.** Khóa cấp cao nhất `"forge": "github" | "gitlab"`. Thiếu khóa là `github`, vĩnh viễn. Giá trị lạ thì exit 66. Lúc chạy không suy forge từ remote; onboard có thể đoán để gợi ý.

**Khối GitLab.** Board GitLab không có `project` và không dùng `repo.remote`; `repo.path` giữ nguyên:

```json
"forge": "gitlab",
"gitlab": { "url": "http://localhost:8929", "project": "sandbox/team/app" }
```

`url` gồm giao thức, host và cổng. Adapter tự đặt `GITLAB_HOST` và `GLAB_API_PROTOCOL` từ đó cho mỗi lần gọi. Token không bao giờ nằm trong config.

**Định danh project.** Chỉ lưu đường dẫn đầy đủ, không lưu ID số. `check` so nó với `path_with_namespace` mà API trả về và báo đường dẫn mới khi project đã đổi tên. Đã thử trên instance (project đổi từ `t08-old` sang `t08-new`): với đường dẫn cũ, REST đọc vẫn trả 200, REST ghi trả 405, GraphQL trả `project: null`.

**Tìm config khi không được truyền**, theo thứ tự:

1. `--config`.
2. `.claude/super-board/active`, nếu có. File này bị gitignore nên worktree của card không có.
3. Các file trong `configs/` (được commit nên worktree nào cũng có), nếu tất cả cùng trỏ về một forge và một repo.

Config mâu thuẫn nhau thì exit 66 và yêu cầu `--config`. Không có config nào thì chạy như GitHub hiện nay. `cleanup-wt.py` gặp lỗi thì bỏ qua phần kiểm tra change và giữ nhánh remote, như khi thiếu `gh` hiện nay.

**Một project, một config.** Hai config có cùng `gitlab.url` và `gitlab.project` là lỗi: `check` báo, `run` từ chối chạy. Lý do: cột là label cố định nên hai config sẽ dùng chung một board.

**Config cũ.** `migrate-config` không ghi thêm `forge`, vì `check` báo đỏ với mọi thay đổi mà migrate đề xuất. `check` kiểm thêm: `forge` hợp lệ; khi là `gitlab` thì khối `gitlab` đủ và đúng dạng. Chuyển board từ GitHub sang GitLab là onboard lại, không phải migrate.

**Một chỗ phân tích remote.** Một hàm trong module forge, lộ ra qua `repo get`. GitHub: phân tích `repo.remote`, thiếu thì lấy `origin`. GitLab: trả thẳng `gitlab.project`. Script khác coi tên repo là chuỗi nguyên vẹn, không tách `owner/name`. Trên GitLab, `check` chỉ cảnh báo khi `origin` có vẻ trỏ sang project khác, vì remote SSH có thể khác host và cổng.

### Chỉnh sau

[Luồng onboard cho board GitLab](11-onboard-cho-gitlab.md) chuyển việc kiểm đường dẫn project đã đổi từ `check` sang `board inspect`, vì `check` chạy offline.

[Cài đặt và tài liệu nói về GitLab thế nào](21-cai-dat-va-tai-lieu.md) mở rộng `gitlab.url`: nhận thêm đường dẫn con, từ chối URL có user, token, query hoặc fragment.
