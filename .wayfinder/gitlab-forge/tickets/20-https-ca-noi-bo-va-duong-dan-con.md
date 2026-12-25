---
title: Thử GitLab qua HTTPS với CA nội bộ và dưới đường dẫn con
label: wayfinder:task
status: closed
assignee: anhhtbk
blocked_by: []
---

## Question

Instance thử hiện chạy HTTP ở gốc của host. GitLab tự host thường chạy HTTPS với chứng chỉ của CA nội bộ, và đôi khi nằm dưới đường dẫn con (`https://cong-ty/gitlab`). Cần thử để biết hỗ trợ được gì:

- `glab` với CA nội bộ: cấu hình ở đâu, và có đặt được theo từng lần gọi như `GITLAB_HOST` không.
- `git` với cùng CA, khi chạy theo cách của `change push` ([Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md)). Nên thử luôn push thật bằng tổ hợp đó; hook của máy chặn `git push` trong phiên agent nên phần này dev chạy tay.
- `glab` với đường dẫn con: `GITLAB_HOST` có nhận không, `glab api` có dựng đúng URL không.

Kết quả là dữ kiện để chốt `gitlab.url` nhận dạng nào và tài liệu ghi giới hạn gì. Dùng instance riêng hoặc proxy đứng trước, không đổi cấu hình của instance thử đang có.

## Resolution

[Script thử](../assets/tls-probe.py) chạy ngày 2026-12-26: [phần chỉ đọc](../assets/tls-probe-result.txt) do agent chạy, [phần push](../assets/tls-probe-result-push.txt) do dev chạy. Mọi phát biểu dưới đây **đã thử** trên CE 19.7.0, `glab` 1.141.0, git 2.54.0, macOS, project private `sandbox/team/t20-tls`, bot là service account role Developer, token scope `api`, trừ chỗ ghi khác.

**Cách dựng.** Proxy TLS tạm trên máy dev đứng trước instance thử, chứng chỉ do một CA tạm ký: `https://localhost:9443` (gốc) và `https://localhost:9444/gitlab` (đường dẫn con). Đường dẫn con là **mô phỏng**: proxy cắt tiền tố và sửa URL trong phản hồi; GitLab không thật sự cài với `relative_url_root`.

**`glab` với CA nội bộ.** Đặt được theo từng lần gọi, không cần login lưu sẵn.

| Cách | Kết quả |
|---|---|
| `GLAB_CA_CERT=<file PEM>` | được |
| `ca_cert` theo host trong config của `glab` | được |
| `SSL_CERT_FILE` | được |
| `GLAB_SKIP_TLS_VERIFY=true` | được, nhưng bỏ kiểm chứng chỉ |
| Không khai CA, hoặc CA khác | exit 1, "failed to verify certificate" |
| File CA không tồn tại | exit 1, "error reading cert file", không gửi request |

**`glab` với đường dẫn con.** `GITLAB_HOST=localhost:9444/gitlab` (có hay không có `https://`), `GITLAB_SUBFOLDER=gitlab` và `GITLAB_API_HOST=localhost:9444/gitlab` đều gọi đúng `/gitlab/api/v4/...`. Không khai thì 404. Với `GITLAB_SUBFOLDER`, các dạng sau đều chạy: `glab api` REST, `--paginate`, GraphQL, `issue create`, `issue list`, `mr create`. Ba cách còn lại chỉ thử `glab api user`.

**`git` theo cách của `change push`.** Thêm `-c http.<url>.sslCAInfo=<file PEM>` vào tổ hợp `git -c` là đủ, ở cả hai dạng URL. `http.sslCAInfo` và `GIT_SSL_CAINFO` cũng được (chỉ thử `ls-remote`). Không khai CA, CA khác hoặc thiếu file: exit 128.

**Push thật.** Năm trường hợp đều thành công và sự kiện push ghi đúng bot: HTTP ở gốc, HTTPS ở gốc, HTTPS dưới đường dẫn con, và hai dạng HTTPS đó khi `origin` là SSH, dùng `insteadOf`. Sau khi push, `.git/config` không có token, CA hay helper. Kết quả này khép lại mục "push thật bằng đúng tổ hợp `git -c`" còn chưa thử ở [Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md).

**URL raw theo SHA** dưới đường dẫn con: người chưa đăng nhập được chuyển tới đúng trang đăng nhập dưới `/gitlab`. Chưa thử tải ảnh khi đã đăng nhập.

**Phát hiện thêm: `glab mr create` và remote SSH.** Khi đứng trong repo có `origin` là SSH khác cổng (`localhost:2224`), `glab mr create` lỗi "none of the git remotes…" dù có `-R`, và `GITLAB_SSH_HOST=localhost` không cứu được. `issue list -R` và `glab api` không bị. Chạy được: `glab api -X POST projects/<đường dẫn mã hóa>/merge_requests`, hoặc chạy `mr create -R` từ thư mục ngoài repo.

### Hệ quả cho spec

- Dữ kiện cho phép `gitlab.url` nhận cả HTTPS với CA nội bộ lẫn đường dẫn con; chốt ở [Cài đặt và tài liệu nói về GitLab thế nào](21-cai-dat-va-tai-lieu.md), gồm cả việc đường dẫn file CA lưu ở đâu.
- Adapter tạo merge request không được phụ thuộc remote của repo: dùng `glab api`, hoặc chạy `glab` ngoài repo.
- Lỗi chứng chỉ là lỗi cấu hình; `board inspect` nên báo riêng, không gộp với mất kết nối.

**Chưa thử:** GitLab thật cài dưới đường dẫn con, Linux và Windows, CA đã nằm trong kho tin cậy của hệ điều hành, mTLS, `glab` cũ hơn 1.141.0.
