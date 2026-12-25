---
title: Hình thức của spec và thứ tự triển khai
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [18-anh-chup-tren-merge-request.md, 19-hook-bao-ve-va-git-sync.md, 20-https-ca-noi-bo-va-duong-dan-con.md, 21-cai-dat-va-tai-lieu.md]
---

## Question

Ticket cuối: khi mọi quyết định khác đã xong, chốt cách gom chúng thành spec.

- Spec là một file hay nhiều, đặt ở đâu trong `docs/`, có ADR nào ngoài [ADR 0001](../../../docs/adr/0001-forge-module-with-github-shaped-schema.md).
- Cắt thành các PR nào, theo thứ tự nào, để mỗi PR đều giữ đường GitHub xanh. Đã biết: mỗi nơi gọi đi theo hai commit, ghim lệnh trước rồi mới chuyển ([Chiến lược test cho backend GitLab](12-chien-luoc-test.md)).
- PR nào gửi upstream được riêng lẻ.
- Những mục "Chưa thử" trong các resolution được kiểm ở bước nào.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Không có từ mới cho [CONTEXT.md](../../../CONTEXT.md).

**Spec.** Ba file tiếng Anh trong `docs/gitlab-forge/`:

| File | Nội dung |
|---|---|
| `contract.md` | Động từ, schema, exit code, file dừng, config. Áp dụng cho cả hai forge |
| `gitlab.md` | Hành vi riêng của GitLab: cột, claim, merge, phê duyệt, bot, push, `429`, onboard |
| `plan.md` | Danh sách PR, tiêu chí nghiệm thu, bảng mục chưa thử |

Spec phải tự đủ: người code không cần mở ticket. Quyết định đã bị ticket sau chỉnh thì chỉ ghi bản cuối. `.wayfinder/` và spec được commit trên fork, không gửi upstream. Việc viết spec thuộc ticket [Viết spec triển khai](23-viet-spec.md).

**ADR.** Thêm hai: [0002](../../../docs/adr/0002-gitlab-columns-are-labels.md) (cột là label) và [0003](../../../docs/adr/0003-gitlab-approval-is-a-comment.md) (phê duyệt là comment `done`). Claim, push bằng bot và xử lý `429` chỉ nằm trong spec.

**Thứ tự PR.** Chặng B không đổi lệnh `gh` nào được phát ra. Mỗi nơi gọi đi theo hai commit: ghim lệnh trước, chuyển sau.

| PR | Nội dung |
|---|---|
| A1 | `git-sync`: nhánh mặc định qua `git ls-remote`, bảo vệ `base_branch` |
| A2 | Hook: token GitLab, file token của bot, push option tự merge |
| B1 | Module forge, adapter GitHub, tìm config, test hợp đồng, test quét kèm danh sách nơi chưa chuyển |
| B2 | Chuyển các nơi đọc card và issue |
| B3 | Chuyển các nơi ghi card và issue, gồm claim/release |
| B4 | Chuyển phần change: thân PR, phê duyệt, cổng merge, lịch sử, push/prune, raw-url. Diff vượt khoảng 800 dòng thì tách cổng merge và phê duyệt ra riêng |
| B5 | Prose, prompt của lane, allowlist, `references/forge/github.md`; danh sách chưa chuyển về rỗng |
| C1 | Nền GitLab: config, `glab` giả, xử lý `429`, CA, động từ đọc, `tests/live/` |
| C2 | Ghi card và issue, claim, `board setup` |
| C3 | Change: tạo, push bằng bot, note, thread, lịch sử |
| C4 | Cổng merge và phê duyệt, exit 10. Đứng riêng để review kỹ |
| C5 | Onboard, tạo và gia hạn bot, `board inspect` |
| C6 | `super-collect`: nguồn `gitlab`, `dropped`, verifier |
| C7 | Tài liệu, `get.sh`, eval, mở khóa GitLab |

**Khóa cho tới khi xong.** Từ C1 tới C6, `run` và onboard từ chối `"forge": "gitlab"` với exit 66 và câu "chưa hỗ trợ xong"; các động từ của module vẫn gọi trực tiếp được để test. C7 gỡ khóa, chỉ sau khi một lượt chạy thật trên instance thử đạt đủ:

- Một card đi từ Ready tới Done do robot merge.
- Một card chờ `done` của người thật rồi mới merge.
- Một card bị GitLab từ chối merge và sang Blocked.
- Một lượt `stop` rồi chạy lại.

**Upstream.** Mọi issue và PR lên upstream do dev duyệt trước khi đăng.

- A1, A2: gửi ngay, từng PR riêng.
- Chặng B: mở issue hỏi maintainer trước B1, kèm ADR 0001; không chờ trả lời. Đồng ý thì gửi lần lượt B1 tới B5.
- Chặng C: chỉ gửi khi chặng B đã được nhận.
- Fork merge `main` của upstream trước mỗi PR của chặng B, nhất là B4.

**Mục "Chưa thử".** Nhóm 1 kiểm trước khi viết code của PR đó; kết quả trái với quyết định thì dừng và hỏi dev.

| Nhóm | Mục |
|---|---|
| 1. Đầu PR | C1: chuỗi đọc CA từ git sang `glab`, thời gian lệnh Bash bị cắt trên từng host (ngưỡng 90 giây), phân trang GraphQL. C3: phiên bản git đầu tiên có `http.proactiveAuth`. C4: diff bị cắt bớt, `rebase_merge`, nhiều wildcard protected branch cùng khớp |
| 2. Ca cố định trong `tests/live/` | `429` khi tạo issue (C2), push bằng bot (C3), cổng merge bằng token từ file (C4), `super-collect` bằng token của bot (C6) |
| 3. Giới hạn, không thử | GitLab cài thật dưới đường dẫn con, mTLS, throttle HTTP do admin bật, Linux và Windows với GitLab thật, ảnh sau khi GitLab dọn repo, ảnh trong email, project 10.000 issue |

### Dữ kiện lúc chốt (2026-12-26)

- Chưa có fork: `anhhtbk/super-board` không tồn tại; dev có quyền READ trên upstream. Phải tạo fork trước A1.
- Upstream có 7 PR đang mở (#104 tới #109, #111), theo tiêu đề thì đụng tới merge gate, đọc GitHub, deps, thân PR, hook và preflight, tức vùng của A2 và chặng B.

### Còn phải xếp khi viết spec

Các mục chưa thử này không có trong bảng dev đã duyệt: `glab` 1.139.0 (mức tối thiểu; mới chỉ thử 1.141.0), CA trong kho của hệ điều hành, token hết hạn tự nhiên, push thật với `merge_request.auto_merge`, regex token mới của hook, tải ảnh dưới đường dẫn con khi đã đăng nhập, và xem ảnh bằng trình duyệt thật.
