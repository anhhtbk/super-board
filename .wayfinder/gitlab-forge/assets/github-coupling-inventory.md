# Kiểm kê điểm ghép nối với GitHub (super-board v3.3.0, commit d0b7d5a)

Kết quả một lượt quét chỉ đọc. Đường dẫn tương đối so với gốc repo; script nằm trong `scripts/` trừ khi ghi khác.

**Tóm tắt:** không có lớp trừu tượng forge. "Host" trong repo nghĩa là agent CLI (`claude`, `codex`, `opencode`), không phải forge. Mọi lời gọi GitHub đi qua `gh`, với JSON và ID Projects v2 rải ở các nơi gọi.

## Khả năng GitHub đang dùng

### Board (Projects v2)
- `super-board-card.sh`: ID (:113), status của card (:129), chuyển cột bằng `updateProjectV2ItemFieldValue` (:154), đọc cả board (:178). Có cache ID project, field, option, item.
- Đọc khác: `super-board-status.py:379` (GraphQL), `super-board-run.sh:126,143,176`, `skills/super-collect/scripts/super-collect-file.sh:144,182`.
- Ghi khác (`item-add`, `item-edit`): `super-qa-file-bug.sh:260,283`, `super-review-file-refactor.sh:214,244`, `super-collect-file.sh:155,161`, `super-board-run.sh:168`.
- Setup và di trú: `super-board-setup.py:572-720, 827-985` (xếp hạng board, ghi lại option của Status bằng `updateProjectV2Field` :597, khôi phục status).
- Prose: `onboard.md:249` (`gh project create`), `second-account.md:40` (`updateProjectV2Collaborators`).
- Chỉ dùng một field là Status. Cột: Backlog, Ready, Building, QA, Review, Blocked, Done.

### Issue
- Tạo, comment, label: `super-qa-file-bug.sh:177,244,250`; `super-review-file-refactor.sh:95,177,191`; `super-collect-file.sh:169,173,216`; `super-board-setup.py:892,909`; `super-board-run.sh:555`; `super-board-stop.sh:109,125`.
- Lịch sử đầy đủ để khử trùng: `super-board-github-read.py:408`.
- Đọc: `super-board-preflight.sh:74,80`, `super-board-skills-ready.py:423`, `super-build-dispatch.sh:100,105`, `super-board-status.py:574`.
- Assignee làm khóa nhận việc: `super-board-run.sh:223,300,403,482,552`; `super-board-stop.sh:123`; `run-workflow.md:240-245`; `run.md:612-630`.
- Phụ thuộc: không native. `super-board-deps.sh:84-195` phân tích `## Blocked by` trong thân issue và `blocked-by:` trong comment.
- Lý do đóng: `stateReason` (`super-board-preflight.sh:74`), `--reason "not planned"` (`block-template.md:75`).
- Không dùng sub-issue native hay milestone.

### Pull request
- Merge: `super-board-merge-gate.sh:349` chạy `gh pr merge --squash --delete-branch --match-head-commit`; đọc head, state, metadata, diff ở :209-240.
- Phê duyệt: `super-board-approval.py:153-180` (quyền collaborator, comment phân trang, `closingIssuesReferences`, nhánh mặc định).
- Sửa thân PR: `super-board-pr-body.sh:82,163` (REST GET và PATCH).
- Liệt kê: `super-board-preflight.sh:72-73`, `super-board-stop.sh:85`, `hooks/cleanup-wt.py:184,187`.
- Khai thác PR: `collect_prs.py:28-41` (PR đã merge, review, `reviewThreads`).
- Tạo draft và chuyển ready (chỉ trong prose): `super-build/SKILL.md:136,146`, `iteration-preamble.md:312`, `ui-refine-loop/SKILL.md:90`, `super-review/SKILL.md:349`, `run.md:457`.
- Review comment và thread (chỉ trong prose): `pr-author-notes.md:39-62`, `super-build/SKILL.md:268`, `super-qa/SKILL.md:712` (`resolveReviewThread`).
- Trạng thái CI (chỉ trong prose): `rate-limit-etiquette.md:41`, `run-workflow.md:331`. Cổng merge chạy `verify_commands` cục bộ; không script nào đọc checks.
- Branch protection: chỉ xuất hiện như lý do từ chối merge (`run.md:481`, `super-review/SKILL.md:388`).
- Không dùng auto-merge native.

### Xác thực và danh tính
- Đăng nhập: `onboard.md:209-212` (`gh auth status`, `login`, `refresh -s project,read:project,repo`); `run.md:66` cũng đòi các scope này.
- Tài khoản bot: `second-account.md:31-88` (`gh auth switch`, classic PAT, mời collaborator). `notifications.bot_identity` là danh tính nhận việc.
- Script dựa vào phiên đăng nhập `gh` sẵn có.
- `hooks/guard-key-literals.py:26` bắt token `gh[pousr]_`; chưa bắt `glpat-`.

### Metadata repo và URL
- Phân tích remote bằng regex `github.com`: `super-board-card.sh:68`, `super-board-merge-gate.sh:148`, `super-board-wave-plan.sh:122`, `super-review-file-refactor.sh:72`, `super-collect-file.sh:86`, `collect_prs.py:59`, `super-board-setup.py:1045`, `pr-shots.sh:40` (chỉ file này từ chối rõ remote không phải GitHub, exit 70).
- Chỉ nhận `owner/name`: `super-board-approval.py:137`, `super-board-github-read.py:406`. Nhóm lồng nhau sẽ hỏng.
- `gh repo view`: `super-qa-file-bug.sh:153,168`, `super-review-file-refactor.sh:86`, `super-collect-file.sh:103`, `git-sync/SKILL.md:79`.
- `gh repo create`: `onboard.md:215`.
- URL cứng: `pr-shots.sh:76` (ảnh raw), `visual.py:436` (avatar), `get.sh:123-152` (tải chính bộ kit).

### Khác
- Giới hạn tốc độ: `super-board-gh-guard.sh:38-80`, `super-board-throttle.sh:44-51`, `super-board-run.sh:276-281`, `rate-limit-etiquette.md`.
- `workflows/super-board-wave.js` không tự gọi `gh`, nhưng prompt cho agent nhúng tham số `gh` (:43-54, :134, :302).
- GitHub Actions (`cross-platform.yml`, `pages.yml`, `release.yml`) là CI của chính bộ kit.

## Đường nối đang có

- `super-board-github-read.py`: gần giống đường nối nhất, chỉ cho lệnh đọc. Thử lại ba lần, kiểm 27 dạng `--kind`, ghi file dừng (exit 79). Giao diện là tham số `gh` thô (:330) và JSON kiểu GitHub. Lệnh ghi đi vòng qua nó.
- `super-board-card.sh`: giao diện động từ hẹp (`move`, `status`, `item-id`, `ids`, `items`), nhưng nhiều nơi gọi vòng qua.
- Config: không có khóa forge. `project` là `{owner, title, number}`, `repo.remote` là URL GitHub. Config nằm ở `.claude/super-board/configs/<slug>.json`; schema ghi tài liệu ở `skills/super-board/references/config-schema.json`.

## Test giả lập GitHub thế nào

- `gh` giả trên PATH: `tests/test-card.sh:19`, `tests/test-setup.sh:132-184` (board có trạng thái), `tests/test_github_reads.py:22`.
- Tiêm phụ thuộc: `CLEANUP_WT_GH`, runner giả trong `test_collect_fetchers.py`, `deps.sh --from <file>`.
- Fixture: `tests/fixtures/deps-issues.json`, `wave-items*.json`, `collect/prs-graphql.json`.
- Eval: `evals/_stubs/bin/gh` (fake 120 dòng, ghi log mọi lời gọi; grader đọc log).
- Bộ chạy: `tests/run-safety.sh`, offline hoàn toàn.

## Số lượng ước tính

| Loại | Số |
|---|---|
| Chỗ gọi `gh` trực tiếp trong code | ~38 (30 shell, 8 Python) |
| Lệnh đọc qua wrapper | ~38 nữa |
| Nhắc `gh <lệnh>` trong prose và JSON của `skills/` | 199 |
| Thao tác GraphQL trong code | 15 (13 query, 2 mutation) |
