---
title: Luồng onboard cho board GitLab
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [06-mo-hinh-board-gitlab.md, 08-config-chon-forge.md, 04-danh-tinh-bot-tren-ce.md]
---

## Question

Đã chốt ở [Cổng merge và phê duyệt trên merge request](10-cong-merge-va-phe-duyet.md): onboard khuyên dùng `merge_method: merge` và in tóm tắt một lần các phần chạy gần đúng. Tài khoản không merge được vào nhánh đích, hoặc `squash_option: never`, làm cổng merge dừng (exit 9), nên cần chốt onboard và `check` phát hiện sớm hai lỗi này thế nào.

Đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md): onboard cấp rule theo từng động từ của `super-board-forge.py`; hướng dẫn riêng của GitLab nằm ở `references/forge/gitlab.md`.

Đã chốt ở [Mô hình board trên GitLab: cột, chuyển cột và trạng thái Done](06-mo-hinh-board-gitlab.md): `board setup` tạo bảy label cột, label `dropped`, ba nhãn định tuyến, và một issue board sáu list chỉ để xem. Card là issue mở có label cột, nên issue có sẵn không tự vào board.

Đã chốt ở [Config chọn forge và định danh project](08-config-chon-forge.md): onboard ghi `forge: "gitlab"` và khối `gitlab: {url, project}`, được đoán forge từ remote để gợi ý; `check` kiểm dạng của khối này, đường dẫn project đã đổi, hai config trùng project, và cảnh báo khi `origin` lệch.

Dữ kiện về danh tính: [nghiên cứu danh tính bot](../research/04-danh-tinh-bot-tren-ce.md). Service account có trên CE Free, Maintainer tạo được, username cố định; token bắt buộc có hạn, tối đa 365 ngày.

Onboard hiện có tám bước: Checks, GitHub, Board, Branch, AGENTS.md, Policies, Bug sources, Review. Bước GitHub kiểm `gh auth` và scope; bước Board tạo hoặc chọn Project và ghi lại option của Status; `super-board-setup.py` có `board-rank` và `board-migrate`.

Cần chốt cho GitLab:

- Onboard nhận biết forge ở bước nào và hỏi gì.
- Bước xác thực kiểm những gì (`glab`, host, scope token, mức quyền trên project).
- Bước Board tạo những gì trên GitLab và có idempotent không.
- `check` và `fix` của setup kiểm tra board GitLab thế nào.
- Luồng tài khoản bot có trong onboard GitLab không.

## Resolution

Dev chốt qua hai vòng thảo luận, đồng ý toàn bộ đề xuất. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md). Luồng GitHub không đổi; các mục dưới là cho board GitLab.

**Nhận biết forge: bước 0.** Checks cài công cụ nên phải biết forge trước. Vẫn giữ 8 bước; bước 2 hiện tên "GitLab".

- Có config: đọc `forge`.
- `origin` là `github.com`: GitHub, không hỏi.
- Remote khác hoặc không có remote: hỏi "Dự án nằm ở đâu?", phương án đoán được đứng đầu. Chọn GitLab thì xác nhận `url` và đường dẫn project.

**Xác thực: bước 2.** Kiểm theo thứ tự, dừng ở lỗi đầu tiên kèm cách sửa:

1. `glab` ≥ 1.139.0.
2. Gọi được `url`, GitLab ≥ 19.7.0.
3. Đã đăng nhập; chưa thì người dùng tự chạy `! glab auth login …`. Agent không chạm vào token.
4. Token có scope `api`. Scope để push chờ [ticket đẩy nhánh](15-day-nhanh-len-gitlab-bang-token.md).
5. Project tồn tại, đường dẫn khớp, role tối thiểu Developer.

Chưa có project: tạo private / dùng project có sẵn / để sau. Hỏi namespace, mặc định là cá nhân; không tự tạo group.

**Board: bước 3.** Không hỏi. Chạy `board setup`, chỉ tạo thứ còn thiếu, không đổi màu hay xóa gì của người dùng. Issue board tên `super-board` phải được tìm trước khi tạo. Issue mở có sẵn không tự vào board; in số lượng và chỉ sang nguồn issue ở bước 7.

**Thiết lập merge: bước 4, sau khi chọn nhánh**, và lặp lại trong `board inspect`:

- `squash_option: never`: chặn, đưa đường dẫn trang thiết lập; không tự sửa.
- Danh tính sẽ chạy board không merge được vào nhánh đích: nâng role, đổi nhánh, hoặc `merge_policy.default: human`. Nếu sẽ dùng bot thì ở đây chỉ tính role bot cần và kiểm người dùng có đủ quyền cấp.
- `merge_method` khác `merge`: chỉ khuyên.

**`check` và `fix`.** `check` chạy offline: có `glab`, khối `gitlab` đúng dạng, hai config trùng project, `origin` lệch (cảnh báo). Phần cần mạng (đường dẫn đã đổi, label, quyền, thiết lập merge) thuộc `board inspect`, gọi ở onboard, self-check và đầu mỗi lượt `run`. `fix` không ghi gì lên GitLab. Điểm này chỉnh lại [Config chọn forge và định danh project](08-config-chon-forge.md), vốn giao việc kiểm đường dẫn đã đổi cho `check`.

**Bot: có, và được khuyên dùng.** Lý do không phải quota mà là phê duyệt: khi super-board dùng chung tài khoản với người, comment `done` do agent đăng không phân biệt được với `done` của người. Dùng service account cấp project.

- **Tạo:** hỏi ở bước 2, tạo ở bước 8 sau "Write everything", bằng login của người dùng. Một lệnh của module forge tạo service account, thêm vào project, cấp token 365 ngày và ghi thẳng vào file; không in token. Lệnh không có trong allowlist của worker. Chạy lại thì dùng lại bot cũ. Username mặc định `<project>-super-board`, trùng thì hỏi tên khác.
- **Không có role Maintainer:** không tạo được bot, ở lại tài khoản của người dùng.
- **Token:** file riêng cho mỗi project, ngoài repo, quyền 0600, dưới `~/.config/super-board/`; adapter truyền qua `GITLAB_TOKEN`. Login `glab` của người dùng giữ nguyên. Đổi lại, token nằm dạng chữ thường trên đĩa. Loại phương án thay login `glab`: keyring chỉ giữ một danh tính mỗi host, nên project thứ hai trên cùng GitLab sẽ chạy bằng bot sai. Loại service account cấp group: quyền rộng hơn cần thiết.
- **Role:** Developer khi người tự merge hết hoặc nhánh đích cho Developer merge. Maintainer chỉ khi robot được merge và nhánh đích đòi Maintainer, có nói rõ trước khi cấp. Không tự nới protected branch.
- **Hết hạn:** còn dưới 30 ngày thì `run` và onboard cảnh báo kèm lệnh gia hạn. Không tự gia hạn; lệnh từ chối khi board đang chạy. Đã hết hạn thì `run` không khởi động, onboard cấp token mới cho cùng bot.
- **Sai danh tính:** `run` so `GET /user` với `bot_identity`, lệch thì exit 66 và chỉ sang onboard. Lệnh chỉ đọc vẫn chạy bằng login của người dùng. Mỗi máy có token riêng của cùng một bot.

### Hệ quả cho spec

- Module forge cần thêm hai động từ, tên gợi ý `auth bot` (tạo hoặc cấp lại) và `auth renew` (gia hạn, phải truyền `expires_at`).
- `board inspect` trả thêm quyền merge, thiết lập squash, hạn token và danh tính đang dùng.
- Push phải dùng cùng file token với adapter.

### Đã thử trên instance (CE 19.7.0, `glab` 1.141.0, project `sandbox/team/t11-onboard`)

- Hai `GLAB_CONFIG_DIR` khác nhau, cùng host, lưu keyring: lần đăng nhập sau ghi đè token của lần trước.
- Đăng nhập lại một bên bằng `--insecure-storage` (token vào `config.yml`, quyền 0600): bên còn lại không gọi được API nữa.
- Tạo label trùng: 409. Thêm list trùng label: bị từ chối. Tạo issue board trùng tên: thành công, ra hai board.
- Username service account đã có người dùng: 400 "Username has already been taken".
- Token Developer đọc được role của chính mình, `merge_method`, `squash_option` và `merge_access_levels` của nhánh.

### Chưa thử

- Hai token cùng sống của một service account: gia hạn token này có để yên token kia không.
- Cổng merge và `git push` chạy bằng token đọc từ file.
