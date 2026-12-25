---
title: Cổng merge và phê duyệt trên merge request
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [01-kha-nang-gitlab-ce-free.md, 07-nguyen-tac-khi-thieu-tinh-nang.md]
---

## Question

Đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md): `change merge` là rule quyền cấp riêng, không có trong allowlist cơ bản. Author notes trên GitLab là thread `resolvable: true` (đã thử), nên project bật `only_allow_merge_if_all_discussions_are_resolved` có thể bị chính các note này chặn merge; cần chốt cách xử lý.

Đã chốt ở [Mô hình board trên GitLab: cột, chuyển cột và trạng thái Done](06-mo-hinh-board-gitlab.md): card có issue đã đóng là Done, nên khi merge tự đóng issue thì card thành Done ngay, kể cả còn label `status::review`.

Dữ kiện: [bảng đối chiếu khả năng tier Free](../research/01-kha-nang-gitlab-ce-free.md).

`super-board-merge-gate.sh` merge bằng `gh pr merge --squash --delete-branch --match-head-commit` sau khi chạy `verify_commands` cục bộ; `super-board-approval.py` kiểm quyền collaborator, comment phê duyệt và `closingIssuesReferences`; `human_approves_merge` và `merge_policy` điều khiển việc ai được merge.

Trên GitLab cần chốt:

- Merge có khóa theo SHA của head bằng cách nào, và xử lý thế nào khi merge request cần rebase hoặc pipeline đang chạy.
- Phương thức merge của project: với `merge` mặc định, squash vẫn ra hai commit; một commit đòi `ff` cộng rebase, mà rebase đổi SHA đã kiểm duyệt. super-board yêu cầu, tự đặt, hay chấp nhận cả hai.
- Quyền merge vào nhánh được bảo vệ: Developer bị từ chối bằng 401 cho tới khi protected branch cho phép; `detailed_merge_status` không tính quyền người gọi.
- Tín hiệu phê duyệt của con người là gì khi approval ở tier Free chỉ là tùy chọn: comment, nút Approve, hay cả hai.
- Ánh xạ quyền: mức nào bên GitLab tương đương quyền được phê duyệt bên GitHub.
- Liên kết merge request với issue để tự đóng issue và chuyển card sang Done.
- Danh sách cụ thể những hành vi thuộc nhóm an toàn (phải dừng thay vì làm gần đúng), theo [nguyên tắc đã chốt](07-nguyen-tac-khi-thieu-tinh-nang.md), và cách báo cho người dùng khi một tính năng ngoài nhóm đó chạy ở chế độ gần đúng.
- Các lý do từ chối merge (protected branch, discussion chưa resolve) được báo lại thế nào.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md) (*Approval*). Hành vi trên GitHub giữ nguyên; các mục dưới là cho board GitLab.

**Phương thức merge.** Chấp nhận cả `merge` lẫn `ff`; super-board không tự sửa thiết lập project và cổng merge không bao giờ gọi API rebase. Merge khóa theo SHA bằng tham số `sha`. Với `merge`: merge ngay, ra hai commit. Với `ff` mà nhánh tụt lại: exit 5, card về Build để rebase, rồi review lại SHA mới. Onboard khuyên dùng `merge`.

**Tín hiệu phê duyệt.** Chỉ comment `done` sau một yêu cầu đã ghim SHA và phạm vi. Nút Approve không được tính; có Approve mà thiếu `done` thì cổng merge nói rõ điều đó.

**Ai được phê duyệt.** Người có role đủ để tự merge vào nhánh đích (đọc từ protected branch), tối thiểu Developer. Người đăng yêu cầu chỉ cần Developer. Tài khoản có `bot: true` không được phê duyệt; đọc bằng `GET /users/:id` vì tác giả của note không có field này.

**Author notes.** Để mở. Chỉ khi project đòi resolve hết thread, ngay trước khi merge, cổng merge resolve những author note do chính super-board tạo và chưa ai trả lời. Thread khác không bị đụng tới và làm merge bị từ chối.

**Pipeline.** Theo đúng thiết lập của project, không thêm luật. Nếu bắt buộc và đang chạy: chờ tối đa 30 phút, trước khi lấy khóa merge.

**Khi không merge được.** Kiểm tra hai lần: lúc bắt đầu, và ngay trước bước migration.

| Nguyên nhân | Kết quả |
|---|---|
| Conflict, cần rebase | Exit 5: về Build |
| Draft, thread chưa resolve, pipeline bắt buộc bị đỏ, thiếu hoặc quá hạn chờ | Exit 10 (mới, chỉ GitLab): card sang Blocked kèm lý do, board chạy tiếp |
| Tài khoản không có quyền merge, `squash_option: never` | Exit 9: giữ nguyên card, dừng để sửa cấu hình |
| Trạng thái lạ, hoặc không rõ đã merge chưa | Exit 79: dừng lượt chạy |

**Nhóm an toàn: không đúng thì dừng, không làm gần đúng.**

1. Merge đúng SHA đã review.
2. Squash thật sự được áp dụng.
3. Người phê duyệt là người thật và đủ quyền.
4. Yêu cầu và `done` chưa bị sửa, khớp SHA và phạm vi.
5. Đọc đủ comment, label, file và diff; GitLab cắt bớt diff thì người phải merge (exit 7).
6. Biết chắc change đã merge hay chưa.

**Phần chạy gần đúng.** Liệt kê trong một bảng ở `references/forge/gitlab.md`; onboard in tóm tắt một lần; không nhắc ở mỗi lượt chạy.

**Liên kết issue.** Dùng `closes_issues`; nhánh đích không mặc định thì đọc `Closes #N` trong thân merge request, như GitHub đang làm. `card move N Done` lo việc đóng issue.

### Hệ quả cho spec

- Module forge cần một động từ đọc trạng thái sẵn sàng merge (tên gợi ý `change mergeable`). Trên GitHub nó không được phát thêm lệnh `gh` nào.
- Exit 10 phải được xử lý ở mọi nơi đang đọc exit code của cổng merge: `run.md`, `super-review/SKILL.md`, `super-board-lane.sh`, `workflows/super-board-wave.js`.
- `super-board-approval.py` giả định `owner/name` và login không có dấu chấm; cả hai chỗ phải nhận đường dẫn nhóm lồng nhau và username GitLab.

### Đã thử trên instance (CE 19.7.0, project `sandbox/team/t10-merge-1798228043`)

- `squash_option: never` cộng `squash=true`: trả 200, `squash: true`, `squash_commit_sha: null`; mọi commit lẻ vào `main`.
- `GET /users/:id` bằng token Developer: `bot` là true với bot của project access token và service account, false với user thường.
- Maintainer sửa được note của người khác, tên tác giả giữ nguyên, `updated_at` đổi. Resolve thread cũng đổi `updated_at`; note thường không resolve được nên `done` không bị ảnh hưởng.
- Merge vào `staging`: `closes_issues` rỗng, issue vẫn mở.
- Pipeline `running` hoặc `failed` khi project không bắt buộc: `detailed_merge_status` là `mergeable`; đã merge thành công với pipeline `failed`.
- Note theo dòng và theo file đều `resolvable: true` và chặn merge bằng 405 khi project đòi resolve hết thread.
- Token Developer đọc được các thiết lập merge của project và danh sách protected branch.

### Chưa thử

- GitLab báo diff bị cắt bớt thế nào (`too_large`, `collapsed`), và phương thức `rebase_merge`.
- Nhiều quy tắc protected branch dạng wildcard cùng khớp một nhánh thì role nào có hiệu lực.
