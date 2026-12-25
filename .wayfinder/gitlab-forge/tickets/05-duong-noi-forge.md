---
title: Đường nối forge đặt ở đâu trong code
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [01-kha-nang-gitlab-ce-free.md, 02-glab-so-voi-gh.md]
---

## Question

Dữ kiện: [bảng `gh` sang `glab`](../research/02-glab-so-voi-gh.md) và [bảng đối chiếu khả năng tier Free](../research/01-kha-nang-gitlab-ce-free.md). Đáng chú ý: `glab` trả payload REST thô, không chọn field như `gh --json`; GraphQL `--paginate` có thể dừng sớm mà không báo lỗi; vài lệnh `glab` báo thành công dù không làm gì (`--assignee +user`) hoặc treo khi không có terminal (`issue board view`).

Hiện không có lớp trừu tượng forge: khoảng 76 chỗ gọi `gh` và 15 thao tác GraphQL rải trong script, và hai chỗ gần giống đường nối (`super-board-card.sh`, `super-board-github-read.py`) đều bị gọi vòng qua. Chọn hình dạng nào để thêm GitLab mà không phá GitHub?

- Một lớp lệnh trung lập (động từ như `card move`, `change merge`) mà mọi script và skill gọi, với một backend cho mỗi forge.
- Hai bộ script song song, chọn theo config.
- Mở rộng hai đường nối sẵn có.

Cần chốt: ranh giới của giao diện (những động từ nào), dạng dữ liệu trung lập trả về, viết bằng shell hay Python, và việc các script hiện tại có buộc phải đi qua nó hay không.

## Resolution

Dev chốt qua ba vòng thảo luận. Lý do và các phương án bị loại: [ADR 0001](../../../docs/adr/0001-forge-module-with-github-shaped-schema.md). Từ ngữ: [CONTEXT.md](../../../CONTEXT.md).

**Hình dạng.** Một module forge với động từ nghiệp vụ, phía sau là adapter GitHub và adapter GitLab. Không có lệnh API thô.

**Đóng gói.** Python, chỉ thư viện chuẩn: lệnh `.claude/bin/super-board-forge.py`, shell gọi qua dòng lệnh, Python import được; mỗi forge một file adapter bên cạnh.

**Đường GitHub.** Được sửa nơi gọi, nhưng lệnh `gh` phát ra giữ nguyên và test hiện có phải xanh mà không sửa kỳ vọng.

**Dữ liệu.** Schema chính thức là đúng tập field kiểu GitHub đang được dùng, có ghi tài liệu. GitLab dịch sang; thứ không có thì trả `null`. `get` và `list` nhận `--fields`, chỉ trong tập này.

**Từ chung** cho pull request và merge request là *change*. Người dùng vẫn thấy tên riêng của từng forge.

**Động từ ban đầu.** Mỗi động từ là một việc super-board cần; chỉ thêm khi có nơi gọi thật.

| Nhóm | Động từ |
|---|---|
| `card` | `list`, `status`, `move`, `add` |
| `issue` | `get`, `list`, `history`, `comments`, `create`, `comment`, `label`, `claim`, `release`, `close` |
| `change` | `get`, `list`, `diff`, `create`, `ready`, `body`, `comment`, `threads`, `resolve`, `approval`, `merge` |
| `run` | `check`, `halt`, `resume` |
| Khác | `label ensure`, `repo get`, `user permission`, `auth status`, `board inspect`, `board setup` |

`card add` và `card move` tách riêng vì trên GitHub hai việc đang chạy lệnh khác nhau. Ở đây chỉ chốt các động từ tồn tại; ngữ nghĩa chi tiết của `card`, `claim`/`release`, `merge`/`approval` và `board setup` thuộc các ticket riêng.

**Lỗi.** Module lo trọn, giống nhau cho cả hai forge:

- Đọc: tối đa ba lần, kiểm tra dữ liệu đủ, rồi ghi file dừng và exit 79. Lỗi vĩnh viễn thì dừng ngay lần đầu.
- Ghi: xét file dừng trước, không tự gửi lại khi chưa rõ kết quả; không rõ kết quả thì ghi file dừng, exit 79.
- Adapter GitLab đọc lại để xác nhận ở những chỗ `glab` báo thành công sai (đã thử trên instance, xem [nghiên cứu `glab`](../research/02-glab-so-voi-gh.md)).
- `--best-effort` cho cả đọc lẫn ghi: thử một lần, không xét và không ghi file dừng, trả mã lỗi. Cần cho `super-board-status.py`, `super-board-stop.sh` (phải nhả card được khi board đang dừng) và `cleanup-wt.py`. `change merge` và `change approval` không nhận cờ này.
- Exit code: 64 sai cách gọi, 66 config, 69 lỗi forge, 3 không tìm thấy, 79 dừng.

**Phạm vi.** Bắt buộc với mọi script, skill và hook chạm tới forge của board. Một test quét code báo lỗi khi `gh` hoặc `glab` được gọi ngoài adapter. Ngoại lệ ghi rõ trong test: `get.sh` và workflow phát hành; `super-board-gh-guard.sh` và `super-board-throttle.sh` (chờ ticket quota); phần di trú board GitHub cũ trong `super-board-setup.py`. `cleanup-wt.py` gọi module nếu có, không thì bỏ qua phần kiểm tra change.

**Script cũ.** `super-board-card.sh` và `super-board-github-read.py` ở lại làm phần ruột của adapter GitHub, không viết lại. Trên board GitLab chúng từ chối và chỉ sang lệnh forge tương ứng. File dừng giữ tên `github-halt.json`.
