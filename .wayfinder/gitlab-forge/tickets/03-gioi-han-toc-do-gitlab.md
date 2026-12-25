---
title: Giới hạn tốc độ trên GitLab self-managed hoạt động thế nào
label: wayfinder:research
status: closed
assignee: 
blocked_by: []
---

## Question

super-board tự bảo vệ quota GitHub (5000 mỗi giờ cho REST và GraphQL) bằng `super-board-gh-guard.sh`, `super-board-throttle.sh` và dòng `gh-quota-on-exit`. Trên GitLab CE 19.7.0 self-managed:

- Giới hạn tốc độ mặc định là gì (bật hay tắt), admin cấu hình ở đâu, áp theo user, IP hay endpoint?
- Có header hay endpoint nào cho biết hạn mức còn lại không (tương đương `gh api rate_limit`)?
- Bị giới hạn thì phản hồi thế nào (mã 429, `Retry-After`)?
- GraphQL có giới hạn độ phức tạp hay kích thước trang khác REST không?
- Giới hạn riêng cho tạo issue, note, hay tìm kiếm.

Ghi rõ giá trị đo được trên instance mặc định.

## Resolution

Chi tiết, số đo và bảng so sánh: [research/03-gioi-han-toc-do-gitlab.md](../research/03-gioi-han-toc-do-gitlab.md).

- **Không có quota theo giờ bật sẵn.** Trên CE 19.7.0 mới cài, mọi throttle tầng HTTP (`throttle_*_enabled`) đều tắt; giá trị chờ sẵn là 7200 request/giờ cho API đã đăng nhập, theo user (đã đo trên instance).
- **Không đọc trước được hạn mức còn lại.** Không có endpoint như `gh api rate_limit`, và response REST lẫn GraphQL không có header `RateLimit-*` khi throttle tắt (đã đo). Header chỉ xuất hiện khi admin bật throttle (theo tài liệu).
- **Thứ thật sự chặn là giới hạn theo hành động, tính theo phút:** search 30/phút theo user, tạo issue 300/phút, tạo note 300/phút, sửa work item 1200/phút; tạo pipeline, tạo MR và resolve thread không giới hạn (đã đo từ `application/settings`).
- **Bị chặn thì nhận `429`**, body JSON, header `Ratelimit-Name: search_rate_limit` và `Retry-After: 60`; `glab` thoát mã 1 với stderr `rate limited by search_rate_limit, retry after 1m0s` (đã đo với search).
- **Bộ đếm search tính cả `GET /projects/:id/issues?search=`** và dùng chung cho mọi worker cùng tài khoản (đã đo). Lọc bằng `labels=` hay `iids[]=` thì không tính.
- **GraphQL không tính điểm tiêu dần.** Chỉ có trần cho mỗi query: độ phức tạp 300 cho admin (đã đo), 250 cho user thường (theo tài liệu và mã nguồn), 200 ẩn danh (đã đo); 100 node mỗi trang; query tối đa 10 000 ký tự, vượt thì `422 Query too large` (đã đo). Vượt độ phức tạp trả HTTP 200 kèm `errors`.
- **Với cơ chế hiện có:** ngân sách số lần gọi phía client (`sb_gh_budget_*`) và backoff giữ được; `sb_gh_guard_check`, `sb_gh_quota_merge`, bảng giá GraphQL và con số trong dòng `gh-quota-on-exit` không có gì tương đương; `throttle.sh` và `github-read.py` cần tín hiệu 429 và mẫu chuỗi của `glab` thay cho "remaining 0".
- Chưa kiểm: hành vi khi bật throttle HTTP, và giới hạn với user không phải admin.
