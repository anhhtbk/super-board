# Tracker wayfinder (local-markdown)

Mỗi map là một thư mục `.wayfinder/<map>/`.

## Wayfinding operations

- **Map:** `.wayfinder/<map>/MAP.md`, frontmatter `label: wayfinder:map`.
- **Ticket con:** một file `.wayfinder/<map>/tickets/NN-<slug>.md`. Danh tính là tên file; tên hiển thị là `title` trong frontmatter.
- **Frontmatter của ticket:**
  - `title`: tên ticket.
  - `label`: `wayfinder:research` | `wayfinder:prototype` | `wayfinder:grilling` | `wayfinder:task`.
  - `status`: `open` | `closed`.
  - `assignee`: để trống là chưa ai nhận. Nhận ticket là ghi tên dev vào đây **trước** khi làm.
  - `blocked_by`: danh sách tên file ticket chặn nó. Tracker này không có blocking native, nên đây là quy ước.
- **Frontier:** ticket `status: open`, `assignee` trống, mọi ticket trong `blocked_by` đều `closed`. Liệt kê bằng `python3 .wayfinder/frontier.py <map>`.
- **Resolution comment:** thêm mục `## Resolution` vào cuối file ticket, đổi `status: closed`, rồi thêm một dòng vào `Decisions so far` của map.
- **Asset:** đặt trong `.wayfinder/<map>/assets/` hoặc `research/`, ticket chỉ liên kết tới.
