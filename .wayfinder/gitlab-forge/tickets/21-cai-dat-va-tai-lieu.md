---
title: Cài đặt và tài liệu nói về GitLab thế nào
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [11-onboard-cho-gitlab.md, 20-https-ca-noi-bo-va-duong-dan-con.md]
---

## Question

Đã chốt ở [Luồng onboard cho board GitLab](11-onboard-cho-gitlab.md): `glab` tối thiểu 1.139.0, GitLab tối thiểu 19.7.0, forge được nhận biết ở bước 0.

Đã chốt ở [Đăng ảnh chụp vào merge request thế nào](18-anh-chup-tren-merge-request.md): danh sách khác biệt có mục Guest trên project private không thấy ảnh, cách sửa là role Planner trở lên.

Đã chốt ở [Hook bảo vệ và git-sync trên GitLab](19-hook-bao-ve-va-git-sync.md): danh sách giới hạn có mục instance đổi tiền tố token thì `guard-key-literals.py` bắt kém hơn.

Dữ kiện từ [Thử GitLab qua HTTPS với CA nội bộ và dưới đường dẫn con](20-https-ca-noi-bo-va-duong-dan-con.md): cả hai đều chạy với `glab` và `git`, khai theo từng lần gọi bằng `GLAB_CA_CERT`, `GITLAB_SUBFOLDER` và `http.<url>.sslCAInfo`. Đường dẫn con mới thử qua proxy mô phỏng.

Cần chốt:

- `install.sh` và `get.sh` có kiểm `glab` không, hay để onboard lo, vì lúc cài chưa biết forge.
- README, `docs/hosts.md`, `CLAUDE.md` và khối quản lý trong AGENTS.md: thêm gì, ở đâu, tránh lẫn "host" với "forge" thế nào.
- Các khác biệt và giới hạn của GitLab được liệt kê ở một chỗ nào.
- `gitlab.url` nhận dạng nào (HTTPS với CA nội bộ, đường dẫn con), theo kết quả của [ticket thử](20-https-ca-noi-bo-va-duong-dan-con.md).
- Đường dẫn file CA lưu ở đâu: config của board được commit, còn đường dẫn file thì khác nhau giữa các máy.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Không có từ mới cho [CONTEXT.md](../../../CONTEXT.md), không cần ADR.

**File CA: đọc từ cấu hình git của máy.** Adapter chạy `git config --type=path --get-urlmatch http.sslCAInfo <gitlab.url>` và truyền kết quả cho `glab` qua `GLAB_CA_CERT` ở từng lần gọi. `change push` và `git fetch` tự dùng cùng cấu hình đó. Đường dẫn CA không nằm trong config của board.

- Git không khai CA: không truyền gì, để `glab` và `git` dùng kho tin cậy của hệ điều hành.
- Lỗi chứng chỉ: `board inspect` báo riêng, kèm lệnh `git config --global http.<url>.sslCAInfo <file>` để người dùng tự chạy. Áp dụng cả khi `origin` là SSH, vì API và push bằng bot vẫn đi qua HTTPS.
- Không bao giờ đặt `GLAB_SKIP_TLS_VERIFY`, kể cả khi git có `sslVerify=false`.
- Loại: file riêng dưới `~/.config/super-board/` và biến môi trường (thêm một nguồn thứ hai cho cùng dữ kiện), config của board (được commit, đường dẫn khác nhau giữa các máy).

**Dạng của `gitlab.url`.** `http(s)://host[:cổng][/đường-dẫn-con]`. Điểm này mở rộng [Config chọn forge và định danh project](08-config-chon-forge.md), vốn chỉ có giao thức, host và cổng.

- Bỏ dấu `/` ở cuối. URL có user, token, query hoặc fragment: exit 66.
- Có đường dẫn con thì adapter đặt thêm `GITLAB_SUBFOLDER`, cách được thử với nhiều lệnh nhất.
- HTTP tới host không phải `localhost` hoặc loopback: cảnh báo token đi dạng chữ thường, không chặn.

**Trình cài đặt.** `install.sh` giữ nguyên. Trong danh sách của `get.sh`, có `gh` hoặc `glab` là đạt và hiện tên công cụ tìm thấy; thiếu cả hai thì hiện `✗ gh/glab`. Không dừng vì thiếu. Onboard đòi đúng công cụ và phiên bản sau khi biết forge ở bước 0. Máy chỉ có `gh` thấy dòng kiểm như hiện nay.

**Tài liệu.**

| Nơi | Thay đổi |
|---|---|
| `docs/forges.md` (mới) | Bảng mỗi forge một dòng: phiên bản tối thiểu, CLI, đăng nhập, khác biệt chính. Phần GitLab: `url`, CA, bot, chuyển board từ GitHub sang (onboard lại). Link tới danh sách khác biệt, không chép |
| `skills/super-board/references/forge/gitlab.md` | Nơi duy nhất liệt kê khác biệt và giới hạn, gồm hai bảng: **Khác biệt** (GitHub làm gì, GitLab làm gì, cách sửa) và **Giới hạn và phần chưa thử** |
| `docs/hosts.md` | Bỏ `gh auth login` khỏi cột đăng nhập; "cần `gh`" thành "cần CLI của forge", link `docs/forges.md`; thêm một câu: *host* chạy agent, *forge* chứa repo và board |
| README | Chỉ phần cài đặt: `gh` thêm "hoặc `glab` cho GitLab self-managed", một dòng link `docs/forges.md`; bước "GitHub" ở Quick start thành "GitHub/GitLab". Tagline, badge và landing giữ nguyên |
| `CLAUDE.md` của repo | Một đoạn "Forge" ngắn: `super-board-forge.py` là đường duy nhất, *forge* khác *host*. Worker rules đổi sang động từ của module |
| Khối AGENTS.md | Chỉ câu cấm merge trực tiếp đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md). Không thêm dòng forge |

### Hệ quả cho spec

- Test mới kiểu `test-hosts-doc.sh`: mọi giá trị `forge` hợp lệ có một dòng trong `docs/forges.md`, và phần Install của README link tới trang đó.
- `tests/test-get.sh` ghim nguyên dòng kiểm (`✓ curl · tar · python3 · gh · jq · node`), nên phải cô lập `glab` của máy chạy test, và thêm ca chỉ có `glab` và ca thiếu cả hai.
- Bảng **Giới hạn và phần chưa thử** gồm ít nhất: đường dẫn con mới thử qua proxy mô phỏng; instance đổi tiền tố token thì `guard-key-literals.py` bắt kém hơn. Bảng **Khác biệt** gồm ít nhất: Guest trên project private không thấy ảnh, và các phần chạy gần đúng ở [Cổng merge và phê duyệt trên merge request](10-cong-merge-va-phe-duyet.md).

### Đã thử

Trên máy dev, git 2.54.0, macOS, **không gọi GitLab**: `--get-urlmatch` chạy offline, chọn mục theo URL khi khớp cả cổng và đường dẫn con, lùi về `http.sslCAInfo` chung khi không khớp, mở rộng `~`, và exit 1 khi không khai. Việc `GLAB_CA_CERT` và `sslCAInfo` chạy với GitLab đã thử ở [Thử GitLab qua HTTPS với CA nội bộ và dưới đường dẫn con](20-https-ca-noi-bo-va-duong-dan-con.md).

**Chưa thử:** cả chuỗi đọc CA từ git rồi truyền cho `glab`; CA nằm trong kho của hệ điều hành; Linux và Windows.
