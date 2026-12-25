---
title: Tài khoản bot trên GitLab CE: project access token có đủ dùng không
label: wayfinder:research
status: closed
assignee: 
blocked_by: []
---

## Question

Đã chốt: board GitLab hỗ trợ cả chạy bằng tài khoản của người dùng lẫn bằng bot. Nếu nghiên cứu này cho thấy bot trên CE không đủ quyền thì lùi về chỉ tài khoản người dùng.

super-board dùng assignee làm khóa nhận việc và có luồng tài khoản thứ hai (`second-account.md`, `notifications.bot_identity`) để tách danh tính agent khỏi người dùng. Trên GitLab CE 19.7.0 tier Free:

- Project access token và group access token có dùng được không, tạo qua UI hay API, ai được tạo?
- Bot user sinh ra từ token có gán làm assignee của issue được không, có tạo, comment, approve và merge merge request được không?
- Tên và username của bot có ổn định để so khớp làm khóa nhận việc không?
- Hạn dùng token và cách xoay vòng.
- Phương án thay thế: một user thường thứ hai, hay service account (có ở Free không).

Thử trên project thử bằng một token thật, không dùng quyền admin của `root` để kiểm tra quyền.

## Resolution

Bot trên CE Free **đủ quyền**, không phải lùi về chỉ tài khoản người dùng. Chi tiết và lời gọi API: [research/04-danh-tinh-bot-tren-ce.md](../research/04-danh-tinh-bot-tren-ce.md).

- **Đã thử trên instance:** project access token và group access token tạo được qua API trên CE 19.7.0 Free; Maintainer của project tạo được, không cần admin.
- **Đã thử trên instance:** bot user làm được assignee duy nhất, comment, mở và approve MR. Merge vào `main` cần role Maintainer; token Developer bị 401.
- **Đã thử trên instance:** username bot là `project_{id}_bot_{hex ngẫu nhiên}`, giữ nguyên qua rotate nhưng đổi hẳn khi tạo token mới. Phải đọc từ `GET /user`; `name` bị che `****` với user thường.
- **Đã thử trên instance:** service account **có trên CE Free** (theo tài liệu: Free từ 18.11, tối đa 100 mỗi instance). Maintainer tạo được, đặt được `username` tùy ý, danh tính sống độc lập với token. Đây là phương án hợp nhất cho `bot_identity`.
- **Đã thử trên instance:** token bắt buộc có hạn, tối đa 365 ngày. Tự rotate bằng `…/self/rotate`; không truyền `expires_at` thì hạn mới chỉ một tuần.
- **Đã thử trên instance:** user thường thứ hai chạy được nhưng cần admin để tạo user và cấp PAT qua API.
- **Phát hiện ngoài câu hỏi (đã thử):** Free chỉ có một assignee. `PUT assignee_ids` và `/assign` ghi đè người đang giữ khóa; GraphQL `issueSetAssignees` `APPEND` thì không ghi đè, nhưng hai `APPEND` đồng thời để lại hai assignee (24/25 lần). Giao thức claim cần ticket riêng.
