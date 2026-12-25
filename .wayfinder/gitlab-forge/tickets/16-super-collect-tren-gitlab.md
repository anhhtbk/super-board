---
title: super-collect trên GitLab: khai thác lịch sử và khử trùng card
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md, 06-mo-hinh-board-gitlab.md]
---

## Question

Đã chốt ở [Cơ chế bảo vệ quota trên GitLab](13-bao-ve-quota-tren-gitlab.md): gặp `429` thì module chờ theo `Retry-After`, gửi lại một lần, vẫn bị chặn thì dừng cả lượt chạy (exit 79). Vì vậy khử trùng bằng `search=` có thể làm dừng lượt chạy khi nhiều lane dùng chung bot. Lọc bằng `labels=`, `iids[]=`, `state=` không tính vào bộ đếm search. Trần độ phức tạp GraphQL của bot là 250.

Đã chốt ở [Chiến lược test cho backend GitLab](12-chien-luoc-test.md): test offline dùng chung một `glab` giả có trạng thái; `super-collect` có cần eval bản GitLab hay không thì chốt ở ticket này.

`super-collect` khai thác PR đã merge cùng `reviewThreads` (`collect_prs.py:28-41`), và khử trùng rồi tạo card vào cột chờ (`super-collect-file.sh`). Đã chốt: mọi việc đi qua động từ của module forge, không có lệnh API thô; trên GitLab, tạo card là tạo issue kèm label `status::backlog`.

Cần chốt cho board GitLab:

- Đọc lịch sử merge request và discussion thay cho `reviewThreads` bằng động từ nào, và trường nào không có tương đương.
- Khử trùng card thế nào khi bộ đếm search chỉ 30 mỗi phút ([nghiên cứu giới hạn tốc độ](../research/03-gioi-han-toc-do-gitlab.md)): đọc toàn bộ lịch sử issue, hay cách khác.
- Project có lịch sử dài thì giới hạn lượng đọc ở đâu, và báo cho người dùng thế nào khi chỉ đọc một phần.
- Card đã `dropped` được đối xử thế nào khi khử trùng.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất. Từ ngữ: [CONTEXT.md](../../../CONTEXT.md).

**Đọc lịch sử change.** Động từ mới `change history --since <ngày> --max <n>`, trả các change đã merge kèm trao đổi. `collect_prs.py` gọi nó và giữ nguyên dạng JSON đầu ra. Trên GitLab:

| Field | Nguồn |
|---|---|
| `comments` | note thường, không resolvable |
| `threads` | note resolvable, gom theo discussion; thread chung có `path: null` |
| `reviews` | `null`: GitLab không có review kèm nội dung như GitHub |
| `superReview` | marker `<!-- super-review:report -->` trong note, như GitHub |

Lọc bằng `mergedAfter` và `notes(filter: ONLY_COMMENTS)`. Không dùng `discussions(first:)` ở cấp merge request: nó không lọc được note hệ thống, nên trang đầu có thể đầy note hệ thống.

**Giới hạn đọc.** Cửa sổ mặc định 14 ngày và `max_prs` 200 giữ nguyên. Mỗi merge request đọc tối đa 100 note; vượt thì change đó mang `partial: true` và báo cáo ghi nguồn `prs` là `truncated`. Đọc bằng `--best-effort`: lỗi thì nguồn là `unavailable`, các nguồn khác vẫn chạy.

**Khử trùng.** `issue history` đọc toàn bộ issue, cả mở lẫn đóng, rồi so fingerprint tại chỗ; không dùng `search`. Không đặt trần. Đọc lỗi hoặc thiếu thì dừng trước khi ghi (exit 79). Cái giá đã chấp nhận: project 10.000 issue tốn khoảng 100 request mỗi lượt đọc.

**Card đã `dropped`.** Không có issue mở nào trùng, và issue trùng đóng gần nhất có `stateReason: NOT_PLANNED`: dry-run in `dropped|#N|…`; `--yes` không ghi gì, in số issue và exit 0. Muốn nhận lại thì gỡ label `dropped`.

- Script chỉ xét `stateReason`, không xét tên forge. `issue history` của adapter GitHub trả `null` vì lệnh `gh` hiện tại không đọc field này, nên GitHub vẫn tạo lại card như trước.
- Chỉ áp dụng cho `super-collect`; cách lane QA và Review khử trùng không đổi.

**Verifier tìm "đã sửa chưa".** `change list --state merged --search "<từ khóa>"`. Adapter GitHub phát đúng lệnh `gh pr list` hiện nay. Adapter GitLab đọc 500 merge request merge gần nhất rồi tự lọc theo tiêu đề và mô tả, không dùng `search`. Chưa đọc hết thì báo rõ, và verifier không được kết luận "chưa ai sửa" chỉ từ kết quả đó.

**Nguồn issue ngoài board.** Trên board GitLab nguồn này tên `gitlab`: giá trị trong `collect.sources`, `--source gitlab`, fingerprint `gitlab|<n>`, label `collect:gitlab`. Dùng tên không khớp forge của board thì exit 64. Trần 300 issue giữ nguyên, chạm trần thì báo. `--adopt` từ chối issue đã đóng.

**Eval.** Không có bản GitLab. Phần khác biệt được kiểm bằng test offline với `glab` giả và bộ test ở `tests/live/`.

### Đã thử trên instance (CE 19.7.0, bằng `root`, chỉ đọc)

- `mergeRequests(state: merged, mergedAfter:, sort: MERGED_AT_DESC)` chạy. 25 merge request kèm 100 note và trạng thái reviewer: độ phức tạp 60.
- `MergeRequest.discussions` không nhận `filter`; `MergeRequest.notes` nhận `ONLY_COMMENTS`. Mỗi note có `discussion{id}`, `resolvable`, `resolved`, `position{filePath}`, `author{bot}`.
- 100 issue kèm mô tả và label: độ phức tạp 38.
- Tìm merge request bằng `search` bị chặn khoảng 30 lần mỗi phút ở cả REST (30 trên 40 qua) lẫn GraphQL (29 trên 40 qua). Lỗi GraphQL khác lỗi REST; chi tiết ghi ở [Cơ chế bảo vệ quota trên GitLab](13-bao-ve-quota-tren-gitlab.md).
- Chưa thử: phân trang trên project lớn, chạy bằng token của bot, thời gian đọc 10.000 issue.
