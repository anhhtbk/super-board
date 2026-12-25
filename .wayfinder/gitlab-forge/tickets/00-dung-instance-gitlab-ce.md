---
title: Dựng instance GitLab CE để kiểm chứng
label: wayfinder:task
status: closed
assignee: anhhtbk
blocked_by: []
---

## Question

Cần một GitLab CE 19.7.0 thật, truy cập được từ máy làm việc, để các quyết định về board, merge và giới hạn tốc độ được thử chứ không chỉ đọc tài liệu.

## Resolution

Đã làm trong phiên vẽ map, theo yêu cầu của dev.

- Cài Kiri 0.3.4 (container runtime) vào `~/.local/opt/kiri`. Formula Homebrew của Kiri lỗi trên Homebrew 7, nên tải bản phát hành trực tiếp và đối chiếu SHA-256.
- Chạy `gitlab/gitlab-ce:19.7.0-ce.0` tại `http://localhost:8929`. API báo `version 19.7.0`, `enterprise: false`.
- Cài `glab` 1.141.0 và đăng nhập bằng `root`.
- Tạo project thử `sandbox/team/super-board-sandbox`.

Chi tiết và cách dừng, xóa: [Instance GitLab để kiểm chứng](../assets/sandbox-instance.md).
