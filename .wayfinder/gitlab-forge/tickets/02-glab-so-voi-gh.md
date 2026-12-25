---
title: glab làm được gì so với các lệnh gh mà super-board gọi
label: wayfinder:research
status: closed
assignee: 
blocked_by: []
---

## Question

Với từng lệnh `gh` trong [bản kiểm kê](../assets/github-coupling-inventory.md), `glab` 1.141 có lệnh tương đương không, và chỗ nào buộc phải dùng `glab api` (REST hoặc GraphQL)?

Phải trả lời ít nhất:

- Xác thực với instance tự host: `glab auth login --hostname`, biến môi trường (`GITLAB_HOST`, `GITLAB_TOKEN`), nhiều host cùng lúc, HTTP so với HTTPS, chứng chỉ tự ký.
- Đầu ra JSON: lệnh nào có `--output json`, có bộ lọc kiểu `--jq` không, phân trang (`--paginate`) hoạt động thế nào.
- `glab` suy ra project từ remote thế nào khi hostname lạ và đường dẫn có nhóm lồng nhau.
- Scope token tối thiểu cho các thao tác của super-board.
- Phiên bản `glab` tối thiểu nên yêu cầu.

Kết quả là bảng `gh` → `glab` cho mọi lệnh trong bản kiểm kê, đánh dấu chỗ không có tương đương trực tiếp.

## Resolution

Đã thử trên CE 19.7.0 với `glab` 1.141.0, project `sandbox/team/t02-glab`. Bảng đầy đủ và chi tiết: [research/02-glab-so-voi-gh.md](../research/02-glab-so-voi-gh.md).

- Issue, label, merge request, comment, thread review và merge có khóa SHA (`glab mr merge --squash --remove-source-branch --sha <sha> --auto-merge=false -y`) đều có lệnh `glab` trực tiếp. [đã thử]
- Board không có lệnh con dùng được cho script (`glab issue board view` treo khi không có terminal). Board, quyền thành viên, file và số dòng của MR, danh sách quá 100 phần tử đều phải qua `glab api`. [đã thử]
- JSON là payload REST của GitLab: không chọn field được, không có `--slurp` hay `--limit`. `glab api --paginate` in các mảng nối nhau; GraphQL `--paginate` dừng sớm nếu có `pageInfo` lồng đứng trước. Độ phức tạp GraphQL tối đa 300. [đã thử]
- Instance HTTP cần `GLAB_API_PROTOCOL=http` hoặc `--api-protocol http`; `GITLAB_HOST=http://...` không đổi giao thức. `glab api --hostname` không nhận cổng. [đã thử]
- Suy ra project từ remote HTTP chạy đúng với nhóm lồng nhau. Remote SSH khác cổng thì không khớp host; cần `GITLAB_SSH_HOST`, `-R` hoặc `GITLAB_REPO`. Trong `glab api` dùng `:fullpath`, không dùng `:namespace/:repo`. [đã thử]
- Scope tối thiểu là `api` (`read_api` chỉ đọc). Vai trò: Developer để tạo nhánh và MR, Maintainer để merge vào nhánh protected mặc định. [đã thử bằng project access token]
- Trên CE Free: issue chỉ một assignee, và `-a +user` báo thành công dù không gán; label `a::b` không loại trừ nhau; không có endpoint hạn mức; không có lý do đóng issue. [đã thử]
- Đề xuất `glab` ≥ 1.139.0 (bản đầu có `glab api --jq`). [ghi chú phát hành]
- Chưa thử: đẩy code qua credential helper của `glab` (hook của máy chặn lệnh push), chứng chỉ tự ký, `glab repo create`.
