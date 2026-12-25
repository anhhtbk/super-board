---
title: GitLab CE 19.7 tier Free làm được gì so với những thứ super-board đang dùng
label: wayfinder:research
status: closed
assignee: 
blocked_by: []
---

## Question

Với từng khả năng GitHub trong [bản kiểm kê](../assets/github-coupling-inventory.md), GitLab CE 19.7.0 tier Free có gì tương đương, thiếu gì, và khác ngữ nghĩa ở đâu?

Phải trả lời ít nhất:

- Issue board cấp project: số board, list theo label, list Open và Closed mặc định, cách chuyển card giữa các list qua API. Scoped label (`status::x`) có trong Free không.
- Trường Status của work item (GitLab 18 trở lên) có dùng được ở Free không.
- Assignee: một hay nhiều; có gán được cho bot user không.
- Quan hệ giữa issue (`relates to`, `blocks`), lý do đóng, issue đóng tự động khi merge request merge.
- Merge request: draft, squash, xóa nhánh nguồn, merge có điều kiện theo SHA của head, approval (tùy chọn hay bắt buộc), discussion và resolve thread, trạng thái pipeline.
- Protected branch và mức quyền (Developer, Maintainer) so với quyền collaborator của GitHub.
- Đường dẫn nhóm lồng nhau trong API (mã hóa URL, ID số).

Kết quả là một bảng đối chiếu, mỗi dòng ghi rõ đã thử trên instance hay chỉ theo tài liệu.

## Resolution

Bảng đối chiếu đầy đủ, kèm lời gọi API đã chạy: [GitLab CE 19.7.0 tier Free so với những gì super-board dùng trên GitHub](../research/01-kha-nang-gitlab-ce-free.md). Mọi dòng dưới đây đã thử trên instance (project `sandbox/team/t01-capabilities`), trừ khi ghi khác.

- **Board:** project có nhiều board, list theo label, list Open và Closed có sẵn. Chuyển cột bằng `PUT projects/:id/issues/:iid` với `add_labels` và `remove_labels` trong một request.
- **Trạng thái:** Free không có trường Status của work item (schema CE không có `WorkItemWidgetStatus`). Label `status::x` tạo được nhưng CE không ép loại trừ: một issue mang được hai label `status::*`.
- **Issue đóng do merge vẫn giữ label trạng thái cũ** và chỉ hiện ở list Closed.
- **Assignee:** chỉ một, gán mới ghi đè lặng lẽ. Gán được cho bot user của project access token.
- **Quan hệ và lý do đóng:** chỉ có `relates_to`; `blocks` trả 400. Không có lý do đóng. `Closes #N` đóng issue khi merge vào nhánh mặc định.
- **Merge request:** draft, squash, xóa nhánh nguồn, chặn theo `sha` (sai trả 409), resolve discussion, commit status đều có. Squash với `merge_method: merge` cho ra hai commit; muốn một commit phải dùng `ff` và rebase, mà rebase đổi SHA.
- **Approval:** tùy chọn, không chặn merge, tác giả tự approve được, không mất khi có commit mới. Approval bắt buộc là Premium (theo tài liệu; các endpoint rule trả 404 trên instance).
- **Quyền:** `main` mặc định chỉ Maintainers merge. Bot Developer merge bị 401 cho tới khi protected branch đặt `merge_access_level=30`.
- **Đường dẫn:** REST nhận ID số hoặc đường dẫn mã hóa URL (`sandbox%2Fteam%2F...`); GraphQL nhận `fullPath` không mã hóa. URL issue có dạng `/-/work_items/N`.
