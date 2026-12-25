---
title: Viết spec triển khai
label: wayfinder:task
status: closed
assignee: anhhtbk
blocked_by: [22-hinh-thuc-spec-va-thu-tu-trien-khai.md]
---

## Question

Viết ba file spec tiếng Anh trong `docs/gitlab-forge/` (`contract.md`, `gitlab.md`, `plan.md`) theo [Hình thức của spec và thứ tự triển khai](22-hinh-thuc-spec-va-thu-tu-trien-khai.md). Đây là đích của map; ticket này chỉ gom quyết định, không viết code sản phẩm.

- Đọc toàn bộ resolution, kể cả các mục "Chỉnh sau", "Bổ sung" và "Hệ quả cho spec". Quyết định bị chỉnh thì chỉ ghi bản cuối.
- Lập danh sách đủ động từ và exit code từ mọi ticket, gồm những động từ và mã thêm sau ticket đường nối forge.
- Mỗi PR trong `plan.md` có: phạm vi, file động tới, test phải có, tiêu chí xong, mục phải thử trước.
- Xếp các mục ở "Còn phải xếp khi viết spec" vào một trong ba nhóm và để dev duyệt.
- Hai quyết định mâu thuẫn hoặc còn chỗ trống thì hỏi dev, không tự chốt.

Xong khi mọi dòng trong "Decisions so far" của map đều có chỗ trong spec và dev đã duyệt.

## Resolution

Spec đã viết xong và dev duyệt ngày 2026-12-26: [contract.md](../../../docs/gitlab-forge/contract.md), [gitlab.md](../../../docs/gitlab-forge/gitlab.md), [plan.md](../../../docs/gitlab-forge/plan.md). Cuối `plan.md` có bảng chỉ chỗ của từng quyết định trong map.

Mười chỗ trống phát hiện khi viết, dev đồng ý toàn bộ đề xuất:

- **Chờ pipeline:** thêm một bước chờ riêng cho GitLab, đứng trước khóa của cổng merge. C4 thử trước xem từng host có giữ được lệnh 30 phút không.
- **Remote không phải GitHub:** `repo raw-url` trả 66, `pr-shots.sh` đổi thành 70 vì test hiện có ghim số đó.
- **Chuyển card đã đóng ra khỏi Done:** exit 64, không ghi gì, không dừng lượt chạy.
- **Merge xong mà squash không được áp dụng:** exit 79, không gửi lại.
- **Đóng card bị bỏ:** `issue close N --dropped`; GitHub gửi `--reason "not planned"`, GitLab gắn label `dropped`.
- **Exit code:** 3 giữ hai nghĩa, một cho module và một cho cổng merge. `change merge` bị GitLab từ chối rõ ràng thì trả 69 kèm lý do dạng JSON.
- **Label chưa tồn tại:** `issue label` và `issue create` trả 3; `label ensure` từ chối `status::*`.
- **`super-board-status.py`:** giữ mã 67.
- **Người merge vào nhánh không mặc định:** giữa các đợt, orchestrator chuyển sang Done những card có change đã merge.
- **Bảy mục chưa thử:** `glab` 1.139.0 (C1) và token hết hạn tự nhiên (C5) thử ở đầu PR; regex token mới của hook là ca offline ở A2; ảnh trong trình duyệt thật xem bằng mắt ở C7; CA trong kho hệ điều hành, push thật với `merge_request.auto_merge` và ảnh dưới đường dẫn con khi đã đăng nhập là giới hạn ghi trong tài liệu.
