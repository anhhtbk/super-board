---
title: Hook bảo vệ và git-sync trên GitLab
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md, 17-board-push-bang-bot.md]
---

## Question

Đã chốt ở [Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md): `git-sync` giữ `git push` thường bằng danh tính người dùng; `change push` tự từ chối nhánh được bảo vệ; `cleanup-wt.py` xóa nhánh bằng `change prune`.

Đã chốt ở [Đăng ảnh chụp vào merge request thế nào](18-anh-chup-tren-merge-request.md): ở repo không có config board, `repo raw-url` chỉ chạy khi `origin` là github.com, remote khác thì exit 66, không đoán là GitLab.

Cần chốt:

- `guard-key-literals.py` bắt thêm những loại token GitLab nào (`glpat-` và các tiền tố khác), và có chặn đọc file token của bot dưới `~/.config/super-board/` không.
- `guard-protected-push.py` có giả định gì về remote GitHub không, và có cần đổi gì không.
- `git-sync` đọc nhánh mặc định bằng `gh repo view`: đổi sang `repo get` thế nào khi skill chạy ở repo không có board.
- Còn hook nào khác chạm tới forge.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Không có từ mới cho CONTEXT.md, không cần ADR.

**`guard-key-literals.py`.** Bắt thêm mọi tiền tố token trong tài liệu GitLab, gộp thành một mẫu: `glpat`, `gloas`, `gldt`, `glrt`, `glrtr`, `glcbt`, `gljsrt`, `glptt`, `glft`, `glimt`, `glagent`, `glwt`, `glsoat`, `glffct`, `glhcat`, theo sau là `-` và ít nhất 20 ký tự chữ, số, `.`, `_` hoặc `-`. Giới hạn: admin đổi tiền tố token của instance thì hook chỉ còn bắt dạng `token = "..."`.

**`guard-secrets.py`.** Chặn thêm:

- mọi đường dẫn dưới `~/.config/super-board/` (token của bot)
- `glab-cli/config.yml`
- lệnh in token: `glab auth status` với `-t` hoặc `--show-token`, và `glab config get token`

Module forge đọc file token bên trong tiến trình nên không bị ảnh hưởng. Không mở rộng sang `gh auth token`, `.netrc` và `gh/hosts.yml`: đó là thay đổi cho đường GitHub.

**`guard-protected-push.py`.** Không có giả định nào về GitHub. Thêm một điều: từ chối push option `merge_request.auto_merge` và `merge_request.merge_when_pipeline_succeeds` với mọi nhánh, vì chúng đi vòng qua cổng merge. Các push option khác không bị chặn. Hook vẫn là opt-in.

**`git-sync`**, một bản prose cho mọi forge:

- Nhánh mặc định đọc bằng `git ls-remote --symref <remote của nhánh> HEAD`, thay `gh repo view`. Không gọi API của forge nên không cần module và chạy được ở repo không có board. Lệnh lỗi thì coi nhánh là được bảo vệ và hỏi người dùng.
- `base_branch` của mọi file trong `.claude/super-board/configs/` cũng là nhánh được bảo vệ, trên cả hai forge.
- Server từ chối push vì lý do khác non-fast-forward (nhánh được bảo vệ, thiếu quyền): dừng và báo nguyên văn, không pull lại.

**`cleanup-wt.py`.** Ngoài việc chuyển sang `change list` và `change prune` đã chốt trước, chỉ sửa chữ: "PR merged on GitHub" thành "PR merged". Trên board GitLab, "gh unavailable" thành "forge unavailable"; trên GitHub giữ nguyên chuỗi này, vì `tests/test-cleanup-wt.sh:93` ghim nó và test hiện có không được sửa kỳ vọng. Điểm giữ nguyên này chỉnh lại đề xuất ban đầu, phát hiện khi ghi resolution.

**Không đổi:** `guard-worktree-path.py`, `guard-delete-outside.py`, `pre-commit-readme.sh`, `dev/gate-skill-evals.py`.

### Hệ quả cho spec

- `git-sync` không gọi `gh` hay `glab`, nên test quét code không cần ngoại lệ API cho nó; ngoại lệ `git push` ở [Board đẩy nhánh bằng danh tính bot thế nào](17-board-push-bang-bot.md) giữ nguyên.
- `tests/test-guard-hooks.sh` thêm ca cho token đứng trần, token trong URL, đường dẫn token, lệnh in token và push option. Token giả trong fixture phải ghép lúc chạy, để hook không chặn chính file test.
- Cập nhật `hooks/README.md` và `skills/git-sync/README.md` theo hành vi mới.

### Đã thử trên instance (CE 19.7.0, `glab` 1.141.0, project `sandbox/team/t19-hooks`)

- Tạo token project, deploy, trigger và runner; phần sau tiền tố dài lần lượt 47, 20, 20 và 56 ký tự, token project và runner có chứa dấu chấm. Đã gọi lệnh thu hồi cả bốn.
- Regex hiện tại của `guard-key-literals.py` chỉ bắt chúng ở dạng `token = "..."`; đứng trần hoặc trong URL thì lọt. Regex của `guard-secrets.py` để lọt mọi đường dẫn và lệnh nêu trên.
- `git ls-remote --symref` trả đúng nhánh mặc định trên GitLab (HTTP) và trên GitHub.

**Chỉ theo tài liệu:** các tiền tố còn lại ([Token overview](https://docs.gitlab.com/security/tokens/)) và hành vi của push option ([tài liệu push option](https://docs.gitlab.com/topics/git/commit/)).

**Chưa thử:** mẫu regex mới, và push thật với `merge_request.auto_merge`.
