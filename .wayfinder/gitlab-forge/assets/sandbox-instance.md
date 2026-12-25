# Instance GitLab để kiểm chứng

- **Phiên bản:** GitLab CE 19.7.0 (`enterprise: false`), image `gitlab/gitlab-ce:19.7.0-ce.0`, arm64.
- **URL:** `http://localhost:8929` (chỉ nghe trên 127.0.0.1). SSH git ở cổng 2224.
- **Runtime:** Kiri 0.3.4, cài ở `~/.local/opt/kiri`, lệnh `kiri` và `docker` ở `~/.kiri/bin` và `~/.local/bin`. Container tên `gitlab-ce`, volume `gitlab-config`, `gitlab-logs`, `gitlab-data`.
- **Truy cập:** `glab` 1.141.0 đã đăng nhập host `localhost:8929` bằng tài khoản `root` (token trong keyring của hệ điều hành, hết hạn 2027-03-25). Dùng `GITLAB_HOST=localhost:8929 glab ...`.
- **Project thử:** `sandbox/team/super-board-sandbox` (nằm trong nhóm lồng nhau, nhánh mặc định `main`).

## Lưu ý

- `root` là admin, nên nó che mất lỗi thiếu quyền. Kiểm chứng về quyền cần một user thường hoặc project access token.
- VM của Kiri ngủ khi rảnh và thức lại khi có request. Nếu `curl http://localhost:8929` không trả lời, chạy `docker start gitlab-ce` rồi đợi khoảng hai phút.
- Dừng: `docker stop gitlab-ce`. Xóa hẳn: `docker rm -f gitlab-ce` và xóa ba volume.
