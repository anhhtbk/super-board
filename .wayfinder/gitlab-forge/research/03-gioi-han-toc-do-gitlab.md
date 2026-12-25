# Giới hạn tốc độ trên GitLab CE 19.7.0 self-managed

Kết quả cho ticket [03](../tickets/03-gioi-han-toc-do-gitlab.md). Đo ngày 2026-12-25 (UTC) trên instance sandbox `localhost:8929`, GitLab CE 19.7.0, `glab` 1.141.0, tài khoản `root` (admin).

Nhãn nguồn dùng trong cả file:

- **[đo]** = đã đo trên instance. Mọi phép đo đều chỉ đọc; không đổi setting nào.
- **[tài liệu]** = theo tài liệu chính thức, chưa kiểm trên instance. Link ở mục [Nguồn](#nguồn).
- **[mã nguồn]** = đọc từ mã nguồn GitLab nhánh `master` (không phải tag 19.7.0).

## Tóm tắt

GitLab self-managed **không có "quota theo giờ" bật sẵn** như 5000/giờ của GitHub. Trên instance mới cài, mọi throttle tầng HTTP đều tắt, nên không có header `RateLimit-*` và không có endpoint nào tương đương `gh api rate_limit`. Thứ thật sự chặn request là các **giới hạn theo hành động** (application limit), tính theo phút, mỗi hành động một bộ đếm riêng. Chặt nhất với super-board là tìm kiếm: 30 request/phút, và bộ đếm này tính cả `issues?search=`.

Hệ quả cho thiết kế: cơ chế "đọc quota còn lại rồi ngủ tới lúc reset" không có gì để đọc. Cơ chế phù hợp là phản ứng với `429` + `Retry-After`, cộng với ngân sách số lần gọi ở phía client.

## 1. Hai tầng giới hạn

| Tầng | Ví dụ | Mặc định | Có header quota không |
|---|---|---|---|
| HTTP (LabKit, dự phòng là `Rack::Attack`) | `throttle_authenticated_api`, `throttle_unauthenticated_api`, web, Git HTTP, files API, packages API, protected paths | **Tắt hết** [đo] | Có `RateLimit-*`, nhưng chỉ khi throttle đang bật [tài liệu] |
| Ứng dụng (application limit) | tạo issue, tạo note, search, `projects_api`, pipeline | Phần lớn **bật**, tính theo phút [đo] | Không. Chỉ có `Ratelimit-Name` và `Retry-After` trên chính response 429 [đo] |

Thứ tự áp dụng ở tầng HTTP: miễn trừ trước (bypass header, allowlist user), rồi rule khớp đầu tiên trong nhóm chung (packages, files, deprecated API, dependency proxy, Git, web, API chung) đếm request [tài liệu: precedence]. Path bắt đầu bằng `/api/` là request API, nên `/api/graphql` rơi vào throttle API chung; tài liệu không nói riêng về GraphQL, đây là suy ra từ quy tắc phân loại theo path.

## 2. Mặc định đo được trên instance mới

Đọc bằng `glab api application/settings` [đo].

### Throttle tầng HTTP: tất cả tắt

| Setting | `_enabled` | Giá trị sẽ dùng nếu bật |
|---|---|---|
| `throttle_authenticated_api` | false | 7200 request / 3600 s, theo user |
| `throttle_unauthenticated_api` | false | 3600 / 3600 s, theo IP |
| `throttle_authenticated_web` | false | 7200 / 3600 s, theo user |
| `throttle_unauthenticated_web` | false | 3600 / 3600 s, theo IP |
| `throttle_authenticated_git_http` | false | 3600 / 3600 s |
| `throttle_authenticated_files_api` | false | 500 / 15 s |
| `throttle_authenticated_packages_api` | false | 1000 / 15 s |
| `throttle_authenticated_deprecated_api` | false | 3600 / 3600 s |
| `throttle_authenticated_mcp` | false | 600 / 60 s |
| `throttle_protected_paths` | false | 10 / 60 s |

`rate_limiting_response_text` = null, tức body mặc định `Retry later` [tài liệu]. Phạm vi theo user hay IP lấy từ [tài liệu: user and IP rate limits]; con số lấy từ instance.

### Giới hạn theo hành động liên quan tới super-board

Giá trị là [đo]; đơn vị thời gian và phạm vi là [tài liệu]. `0` nghĩa là tắt.

| Setting | Giá trị | Đơn vị, phạm vi | Ghi chú |
|---|---|---|---|
| `issues_create_limit` | **300** | mỗi phút, theo project và theo user | Tài liệu `content_creation` ghi mặc định là tắt (0); instance mới cài lại trả 300. Tin số đo. |
| `notes_create_limit` | 300 | mỗi phút, theo user | Tính cả comment đăng từ một review. Có allowlist `notes_create_limit_allowlist_raw` (đang rỗng). |
| `notes_update_limit` | 300 | mỗi phút, theo user | Tài liệu ghi self-managed mặc định 0; instance trả 300. |
| `draft_notes_create_limit` | 0 | tắt | |
| `discussions_resolve_limit` | 0 | tắt | Resolve thread không bị giới hạn. |
| `merge_requests_create_limit` | 0 | tắt | |
| `merge_requests_update_limit` | 600 | mỗi phút, theo user | |
| `merge_requests_rebase_limit` | 30 | mỗi phút, theo user | Tài liệu ghi mặc định 0; instance trả 30. |
| `merge_requests_read_diffs_limit` | 300 | mỗi phút, theo user hoặc IP | Đọc diff qua REST. |
| `work_item_update_limit` | 1200 | mỗi phút, theo user | Sửa issue, epic, work item. |
| `work_item_move_limit` | 100 | mỗi phút, theo user | |
| `label_delete_limit` | 500 | mỗi phút, theo user | |
| `search_rate_limit` | **30** | mỗi phút, theo user | Chặt nhất. Xem mục 4. |
| `search_rate_limit_unauthenticated` | 10 | mỗi phút, theo IP | |
| `project_api_limit` | 400 | mỗi phút | `GET /projects/:id` |
| `projects_api_limit` | 2000 | mỗi 10 phút | `GET /projects` |
| `group_api_limit` / `groups_api_limit` | 400 / 200 | mỗi phút | |
| `project_members_api_limit` | 200 | mỗi phút | |
| `users_get_by_id_limit` | 300 | mỗi 10 phút, theo user | `GET /users/:id` |
| `project_jobs_api_rate_limit` | 600 | mỗi phút, theo user | `GET /projects/:id/jobs` |
| `pipeline_limit_per_project_user_sha` | 0 | tắt | Tạo pipeline theo project + user + SHA. |
| `pipeline_limit_per_user` | 0 | tắt | |
| `pipeline_cancel_limit_per_user_project` | 120 | mỗi phút | |
| `pipeline_retry_limit_per_user_project` | 200 | mỗi phút | |
| `job_retry_limit_per_user_project` | 320 | mỗi phút | |
| `git_push_pipeline_limit` | 4 | pipeline cho mỗi lần push | |
| `project_hooks_create_limit` | 5 | mỗi phút | |
| `raw_blob_request_limit` | 300 | mỗi phút, theo project và path | |
| `description_and_note_max_size` | 1048576 | byte | Kích thước tối đa mô tả và comment. |

Plan limits (`glab api application/plan_limits`) [đo]: `web_hook_calls` = 0 (không giới hạn), `ci_active_jobs` = 0, `ci_pipeline_size` = 0, `draft_notes_per_merge_request` = 200.

Giới hạn cứng không cấu hình được [tài liệu: instance limits]: 5000 comment cho mỗi issue, MR hoặc commit; 100 label cho mỗi work item; 200 assignee; offset phân trang tối đa 50000.

### Admin cấu hình ở đâu

- **Admin > Settings > Network**: throttle user và IP, giới hạn issue, note, MR, pipeline, search, import/export [tài liệu].
- **Application settings API** (`PUT /application/settings`): mọi key ở bảng trên [đo: key có trong payload].
- **Plan limits API** hoặc Rails console: webhook, CI [tài liệu].
- **Biến môi trường** (cần restart Puma): `GITLAB_THROTTLE_USER_ALLOWLIST` (danh sách user id được miễn, từ 19.4 miễn cả các application limit theo user), `GITLAB_THROTTLE_BYPASS_HEADER`, `GITLAB_THROTTLE_DRY_RUN` [tài liệu].

## 3. Đọc hạn mức còn lại

**Không có endpoint nào tương đương `gh api rate_limit`** [tài liệu: không trang nào mô tả; đo: không thấy].

Header trên response bình thường khi mọi throttle đang tắt [đo]:

- REST `GET /version`, `GET /projects`, `GET /search`, `GET /projects/:id/issues`: **không có** header `RateLimit-*` nào.
- GraphQL `POST /api/graphql`: cũng không có.
- Request ẩn danh (`curl`): cũng không có.

Khi admin bật throttle tầng HTTP, mọi response có thêm [tài liệu, chưa đo vì không được đổi setting]:

| Header | Ý nghĩa |
|---|---|
| `RateLimit-Limit` | Hạn mức quy về mỗi phút |
| `RateLimit-Name` | Tên throttle đang đếm, ví dụ `throttle_authenticated_api` |
| `RateLimit-Observed` | Số request đã đếm trong cửa sổ |
| `RateLimit-Remaining` | Còn lại |
| `RateLimit-Reset` | Thời điểm reset, Unix time |

Header chỉ phản ánh throttle HTTP chặt nhất. Application limit (search, issue, note) **không bao giờ** hiện trong các header này [tài liệu], nên ngay cả khi bật throttle, client vẫn không đọc trước được mình còn bao nhiêu lượt search.

## 4. Khi bị giới hạn

Đo bằng cách gửi 31 request `GET /search` trong cùng một phút (giới hạn 30) [đo]:

```
HTTP/1.1 429 Too Many Requests
Content-Type: application/json
Ratelimit-Name: search_rate_limit
Retry-After: 60

{"message":{"error":"This endpoint has been requested too many times. Try again later."}}
```

- Request 1 đến 30 trả 200, request 31 trả 429 [đo].
- `Retry-After` luôn là `60`, không đếm lùi: request bị chặn vài giây sau vẫn nhận `60` [đo].
- Không có `RateLimit-Remaining`, `RateLimit-Reset` trên response 429 của application limit [đo].
- Cửa sổ có vẻ cố định theo phút đồng hồ: một loạt 31 request vắt qua ranh giới phút thì không bị chặn [đo một lần, suy ra; tài liệu không nói rõ]. Vậy thời gian chờ thật thường ngắn hơn 60 s.
- `glab api` thoát với **mã 1** và in ra stderr: `glab: rate limited by search_rate_limit, retry after 1m0s` [đo]. `glab` không tự thử lại.
- Bộ đếm search dùng chung cho `GET /search`, `GET /projects/:id/search` và **`GET /projects/:id/issues?search=...`** [đo]. Cùng lúc đó `GET /projects/:id/issues` không có `search=` vẫn trả 200 [đo].
- Bộ đếm này không chặn endpoint khác (`GET /version` trả 200) và không chặn GraphQL `projects(search:)` [đo].

Với throttle tầng HTTP [tài liệu, chưa đo]: status 429, body văn bản thuần `Retry later` (đổi được), có `Retry-After` và `RateLimit-ResetTime`.

Không có khái niệm "secondary rate limit" hay 403 do quota như GitHub [tài liệu: không trang nào mô tả].

## 5. GraphQL

| Giới hạn | Giá trị | Nguồn |
|---|---|---|
| Độ phức tạp tối đa, admin | **300** | [đo] `queryComplexity{limit}` trả 300 với `root`; [mã nguồn] `ADMIN_MAX_COMPLEXITY = 300` |
| Độ phức tạp tối đa, user thường | 250 | [tài liệu]; [mã nguồn] `AUTHENTICATED_MAX_COMPLEXITY = 250`. Chưa đo vì chưa có token user thường. |
| Độ phức tạp tối đa, ẩn danh | 200 | [đo] |
| Độ sâu tối đa | 20 (đã đăng nhập), 15 (ẩn danh) | [mã nguồn] |
| Kích thước trang | 100 node mỗi connection; xin nhiều hơn thì chỉ trả tối đa | [tài liệu]; [mã nguồn] `default_max_page_size 100` |
| Kích thước query | 10 000 ký tự | [đo] query ~10 130 ký tự trả `422` với `{"errors":[{"message":"Query too large"}]}` |
| Timeout | 30 s | [tài liệu] |

Hành vi đo được:

- Vượt độ phức tạp trả **HTTP 200** với `errors`: `Query has complexity of 309, which exceeds max complexity of 300` [đo]. `glab` vẫn báo lỗi vì thấy `errors`.
- Tự đo chi phí bằng cách thêm `queryComplexity { score limit }` vào query [đo]. Ví dụ: `currentUser{username}` = 5; projects → issues → notes lồng ba tầng `first:100` = 79.
- **Độ phức tạp là trần cho mỗi query, không phải ngân sách tiêu dần.** Không có "điểm" bị trừ theo giờ như GitHub; chạy lại cùng query bao nhiêu lần cũng không hết [đo: không có bộ đếm nào trong response; tài liệu].
- GraphQL không có giới hạn tốc độ riêng; nó chỉ chịu throttle API chung nếu admin bật [tài liệu, suy ra từ phân loại theo path], cộng vài application limit theo mutation (sửa note, resolve thread, tạo MR) [tài liệu].
- Lưu ý: trần 300 chỉ dành cho admin. Query viết và thử bằng `root` có thể vượt 250 và hỏng khi bot là user thường.

REST: `per_page` mặc định 20, tối đa 100; xin `per_page=200` thì header trả `X-Per-Page: 100` [đo]. Trên 10 000 bản ghi thì mất `X-Total` [tài liệu].

## 6. So sánh với cơ chế bảo vệ quota GitHub hiện có

| Cơ chế hiện tại | Dựa vào đâu trên GitHub | Trên GitLab CE mặc định | Kết luận |
|---|---|---|---|
| `sb_gh_guard_check <min>`: đọc quota, ngủ tới reset nếu thấp (`gh-guard.sh`, và `gh_rate_guard` trong `super-board-run.sh`) | `gh api rate_limit` + GraphQL `rateLimit` | Không có endpoint, không có header khi throttle tắt | **Không có tương đương.** Chỉ làm được khi admin bật `throttle_authenticated_api`, và khi đó phải đọc `RateLimit-Remaining` từ header của một request thật. |
| `sb_gh_quota_merge`: sửa số GraphQL do REST báo sai | Hai bucket REST và GraphQL tách nhau | Không có bucket; REST và GraphQL chung một throttle API nếu bật | **Không cần.** |
| `sb_gh_guard_summary` và dòng `gh-quota-on-exit: graphql=<n>/5000 rest=<n>/5000` | Số còn lại của hai bucket | Không có số nào để in | **Không có tương đương trực tiếp.** Thứ in được là số lần gọi worker đã dùng (bộ đếm phía client) và số lần gặp 429. Dòng này được kiểm trong `tests/test_writing_format.py`, nên đổi format phải đi qua `writing-standard.md`. |
| `sb_gh_budget_init/spend` (150 mỗi worker, 50 mỗi sub-agent, exit 73) | Tự đếm phía client | Tự đếm phía client | **Giữ nguyên được.** Không phụ thuộc forge. Đây là cơ chế chủ động duy nhất còn nghĩa trên GitLab. |
| Bảng giá GraphQL (điểm cho mỗi lệnh) và quy tắc "ưu tiên REST" | GraphQL tính điểm theo số node | Không tính điểm; chi phí chỉ là trần độ phức tạp cho mỗi query | **Lý do biến mất.** Chọn REST hay GraphQL theo tính năng, không theo giá. Thay bảng giá bằng danh sách giới hạn theo hành động ở mục 2. |
| "Một lần đọc cho mỗi quyết định", không lặp `sleep` quanh lệnh gọi | Mỗi vòng tốn điểm | Mỗi vòng tốn một lượt của giới hạn theo phút | **Vẫn đúng**, nhất là với search (30/phút). |
| Tin mã thoát của `super-board-card.sh move`, không đọc lại cả board | `item-list` tốn ~200 điểm | Không tốn điểm, nhưng vẫn là request thừa | **Vẫn hợp lý**, lý do nhẹ hơn. |
| Backoff khi gặp 403 hoặc `secondary rate limit`: ngủ 60 s | 403 + chuỗi lỗi của GitHub | 429 + `Retry-After` (đo được: 60) | **Có tương đương, và rõ hơn.** Ngủ theo `Retry-After`. Nhận diện bằng mã 429, header `Ratelimit-Name`, hoặc chuỗi stderr của `glab`. |
| `super-board-throttle.sh`: thu hẹp `max_workers` 3 → 2 → 1 khi một wave chạm trần giờ | `graphql remaining 0` hoặc regex lỗi rate limit trong kết quả lane | Không có "remaining". Chỉ còn tín hiệu là lane báo 429 | **Tương đương một nửa.** Bậc thang vẫn dùng được, nhưng tín hiệu phải là 429. Regex hiện tại không khớp chuỗi của GitLab (`rate limited by <name>` và `requested too many times`); cần thêm mẫu. Vì giới hạn tính theo phút chứ không theo giờ, việc ghi vĩnh viễn bậc hẹp vào config có thể là phản ứng quá tay. |
| `super-board-github-read.py` exit 79 dừng cả run khi đọc bắt buộc thất bại; nhận diện `rate limit|secondary rate` | Chuỗi lỗi của `gh` | `glab` thoát mã 1, stderr có `rate limited by` | **Cần bản tương ứng cho `glab`** với mẫu chuỗi khác. Mã thoát 1 của `glab` không phân biệt 429 với lỗi khác; phải đọc stderr hoặc dùng `-i` để lấy status. |

Điểm GitLab có mà GitHub không có, đáng đưa vào thiết kế:

- **Search 30/phút dùng chung giữa mọi worker cùng tài khoản bot**, và tính cả `issues?search=`. Ba lane chạy song song, mỗi lane khử trùng card bằng search, có thể chạm trần trong vài giây. Lọc bằng `labels=`, `iids[]=`, `state=` không tính vào bộ đếm này [đo: `issues` không có `search=` vẫn 200 trong lúc bị chặn].
- **Admin gỡ được giới hạn cho bot**: allowlist theo username cho note và search (`notes_create_limit_allowlist_raw`, `search_rate_limit_allowlist_raw`), hoặc `GITLAB_THROTTLE_USER_ALLOWLIST` cho mọi thứ [tài liệu; key allowlist có trên instance: đo].
- **Giới hạn do admin của từng instance quyết định**, nên super-board không thể giả định một con số cố định như 5000. Có thể đọc `application/settings` để biết, nhưng endpoint đó cần quyền admin, mà bot thì không nên là admin.

## Giới hạn của nghiên cứu này

> Bổ sung 2026-12-26: đã đo lại bằng bot Developer (giới hạn note, search, độ phức tạp GraphQL 250). Kết quả ở [Cơ chế bảo vệ quota trên GitLab](../tickets/13-bao-ve-quota-tren-gitlab.md).

- Mọi phép đo dùng `root` (admin). Chưa kiểm xem user thường có bị giới hạn khác không, ngoài trần độ phức tạp GraphQL lấy từ mã nguồn.
- Hành vi của throttle tầng HTTP khi bật (header `RateLimit-*`, body `Retry later`) chỉ lấy từ tài liệu, vì ticket không cho đổi setting dùng chung.
- Giới hạn tạo issue và note (300/phút) đọc từ setting, chưa kích hoạt thử vì cần hơn 300 request ghi.
- Tổng cộng đã gửi khoảng 125 request tới instance, trong đó ba loạt search khoảng 31 đến 33 request; mỗi loạt làm `root` bị chặn search tối đa một phút.
- Tài liệu được đọc qua bản tóm tắt của công cụ fetch, không phải nguyên văn; ba chỗ tài liệu lệch với instance đã ghi trong bảng mục 2.

## Nguồn

- [Rate limits](https://docs.gitlab.com/security/rate_limits/)
- [User and IP rate limits](https://docs.gitlab.com/administration/settings/user_and_ip_rate_limits/) (header, 429, allowlist, dry run)
- [Rate limit precedence](https://docs.gitlab.com/rate_limits/precedence/)
- [Content creation rate limits](https://docs.gitlab.com/rate_limits/content_creation/) (issue, note, MR, resolve thread)
- [Non-configurable rate limits](https://docs.gitlab.com/rate_limits/non_configurable/)
- [Application limits](https://docs.gitlab.com/administration/instance_limits/) (search, comment, label, phân trang)
- [CI/CD limits](https://docs.gitlab.com/administration/settings/rate_limit_on_pipelines_creation/) (pipeline, job)
- [GraphQL API: limits](https://docs.gitlab.com/api/graphql/)
- [REST API: pagination](https://docs.gitlab.com/api/rest/)
- Mã nguồn: [`app/graphql/gitlab_schema.rb`](https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/graphql/gitlab_schema.rb) (hằng số độ phức tạp, độ sâu)
- Instance: `GET /application/settings`, `GET /application/plan_limits`, `glab api -i` trên REST và GraphQL
