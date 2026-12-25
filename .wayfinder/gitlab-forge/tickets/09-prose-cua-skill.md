---
title: Prose của skill nói về forge thế nào
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md]
---

## Question

Đã chốt ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md): mọi skill phải đi qua module forge, nên hướng "prose gọi lớp lệnh trung lập" đã được chọn. Phần còn mở là cách viết prose, thuật ngữ và test; prompt nhúng lệnh `gh` còn nằm ở `super-board-lane.sh` và `super-board-codex-wave.sh`.

Có 199 chỗ trong `skills/` nhắc `gh <lệnh>`, phần lớn là chỉ dẫn để agent tự chạy; prompt trong `workflows/super-board-wave.js` cũng nhúng tham số `gh`. Agent trên board GitLab phải nhận được chỉ dẫn đúng.

Các hướng:

- Prose gọi lớp lệnh trung lập, không nhắc `gh` hay `glab`.
- Prose giữ `gh`, kèm một file tham chiếu ánh xạ sang `glab` cho từng forge.
- Hai bản prose, chọn khi cài.

Cần chốt hướng đi, cách xử lý các thuật ngữ (pull request so với merge request, Project so với board) trong `writing-standard.md` và các template, và cách giữ `tests/test_writing_format.py` cùng các eval xanh.

## Resolution

Dev chốt qua hai vòng thảo luận. Prose chung chỉ gọi `super-board-forge.py`, không nhắc `gh` hay `glab`; một bản prose cho mọi forge.

**Từ ngữ.** Prose cho agent giữ chữ "PR", kèm một dòng quy ước trong `writing-standard.md`: PR nghĩa là change, trên GitLab là merge request. Ngoại lệ này đã ghi vào [CONTEXT.md](../../../CONTEXT.md). Tên sẵn có (`super-board-pr-body.sh`, `prUrl`, khóa config) giữ nguyên.

**Chữ người dùng thấy.** Module trả sẵn tham chiếu của change qua field `ref` (`#12` trên GitHub, `!12` trên GitLab) và agent chép nguyên, vì `#12` trên GitLab trỏ sang issue. Chữ "PR" hay "merge request" do agent theo quy ước. `Closes #N` và `Refs #N` không đổi. Template PR body dùng chung, không có bản GitLab.

**Nội dung riêng của một forge** (bảng giá GraphQL, scope xác thực, tài khoản thứ hai, API review comment) nằm ở `skills/super-board/references/forge/github.md` và `forge/gitlab.md`. Agent chỉ đọc file của forge đang dùng.

**Động từ thêm** vào danh sách của [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md):

- `issue comment --edit <id>` và `change comment --edit <id>`: cho comment sửa tại chỗ như Reviewer report.
- `change note`: tạo hoặc sửa note theo file hoặc theo dòng, cho author notes.
- `help --lane <lane>`: xem dưới.

super-qa tìm board theo tiêu đề chỉ còn cho GitHub, nằm trong adapter; trên GitLab nó đọc board từ config.

**Prompt của lane.** Bỏ bảng "Read shapes" và khái niệm `--kind` khỏi `super-board-wave.js` và `super-board-lane.sh`. Agent chạy `super-board-forge.py help --lane <lane> --config <cfg>` lúc bắt đầu; lệnh in ra forge, cách gọi tên change, file `references/forge/<forge>.md` cần đọc, các động từ của lane, và nghĩa của exit 64, 3, 79. Đây là nguồn duy nhất cho hai bản prompt. Luật dừng (exit 79, exit 9, không gửi lại lệnh ghi) vẫn viết thẳng trong prompt.

**Allowlist.** Cấp rule theo từng động từ, không bao giờ `super-board-forge.py:*`, vì rule đó cho mọi worker quyền merge. `change merge` không có trong bộ cơ bản, là lựa chọn riêng như `Bash(gh pr merge:*)` hiện nay. Động từ phải đứng ngay sau tên lệnh, trước mọi cờ, để rule khớp được. Board GitHub mới không cần rule `gh …` cho worker; rule cũ trong máy người dùng không bị xóa.

**Ngoài prompt.**

- Khối super-board trong `AGENTS.md`: "NEVER merge directly (`gh pr merge`, `glab mr merge`, web button): merge gate only".
- Lane prompt giữ nguyên chuỗi "Never run bare gh pr merge" (`tests/test-codex-lane.sh` ghim nó), thêm `glab mr merge` ngay sau.
- `pr-security-review`: `allowed-tools` đổi `Bash(gh pr view:*)` thành rule cho `super-board-forge.py change get`.

**Test và eval.**

- Test quét `gh`/`glab` mở rộng sang `skills/**`, `workflows/` và prompt trong script. Miễn: `references/forge/*.md`, phần onboard riêng của từng forge, và danh sách ghi rõ các câu cấm.
- `tests/test_run_allowlist.py` cập nhật theo allowlist mới.
- Grader `evals/review-remembers/graders/loaded-prior.md` đọc log của `gh` giả thay vì khớp lệnh agent gõ. Grader khác giữ nguyên.
- `tests/test_writing_format.py` không ghim lệnh `gh` nào, nên không cần đổi vì quyết định này.

### Đã thử trên instance (CE 19.7.0, project `sandbox/team/t01-capabilities`)

- `POST /markdown` render đúng alert `[!NOTE]`, `<details>`, `<img width>`, checklist và khối mermaid; marker `<!-- sb:… -->` còn nguyên; `#1` thành link issue, `!1` thành link merge request.
- Note mức file: `POST merge_requests/:iid/discussions` với `position_type: file` và đủ ba SHA, sửa bằng `PUT`, xóa bằng `DELETE` đều chạy. Thử bằng `root` trên merge request đã merge. Note này có `resolvable: true`.
