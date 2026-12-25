# GitLab CE 19.7.0 tier Free so với những gì super-board dùng trên GitHub

Kết quả nghiên cứu cho ticket [01](../tickets/01-kha-nang-gitlab-ce-free.md), ngày 2026-12-26.

## Cách kiểm chứng

- **Instance:** GitLab CE 19.7.0 tại `http://localhost:8929`. `GET /api/v4/version` trả `"enterprise": false, "plan": "free"`.
- **Project thử:** `sandbox/team/t01-capabilities` (ID 2), còn nguyên để xem lại. Trong đó có board `super-board` (ID 1) với 7 list `status::*`, 4 issue, 4 merge request đã merge, và hai project access token `t01-bot-dev` (Developer), `t01-bot-maint` (Maintainer).
- **Ai gọi:** `root` (admin) qua `glab api`, trừ các phép thử về quyền thì dùng hai bot ở trên qua `curl` với header `PRIVATE-TOKEN`.
- **Cột "Nguồn":** *đã thử* nghĩa là đã chạy đúng lời gọi đó trên instance và thấy kết quả ghi trong bảng. *Tài liệu* nghĩa là chỉ đọc trang docs.gitlab.com được dẫn, chưa chạy.
- Trong các lời gọi bên dưới, `$P` là ID project hoặc đường dẫn đã mã hóa URL, `$H` là `http://localhost:8929/api/v4`.

## Ba lời gọi được yêu cầu

### Chuyển issue giữa các cột của board bằng label

```bash
glab api -X PUT "projects/$P/issues/1" \
  -f add_labels="status::building" \
  -f remove_labels="status::backlog,status::ready"
```

Trả về issue với `labels: ["status::building"]`. Thêm và gỡ nằm trong cùng một request, nên không có khoảnh khắc issue mang hai label hay không mang label nào. Phải liệt kê label cũ trong `remove_labels`: CE không tự gỡ (xem dòng scoped label).

### Merge một merge request với squash, chặn theo SHA, xóa nhánh nguồn

```bash
glab api -X PUT "projects/$P/merge_requests/1/merge" \
  -f sha="$HEAD_SHA" \
  -F squash=true \
  -F should_remove_source_branch=true \
  -f squash_commit_message="feat: feature A (!1)"
```

Trả về `state: merged`, có `squash_commit_sha` và `merge_commit_sha`. Sau đó `GET projects/$P/repository/branches/feat-a` trả 404.

Khi `sha` không khớp head hiện tại, API trả **HTTP 409** với thông báo `SHA does not match HEAD of source branch: <sha thật>`.

### Resolve một discussion

```bash
glab api -X PUT "projects/$P/merge_requests/1/discussions/$DISCUSSION_ID?resolved=true"
```

Trả về discussion, mọi note trong đó có `resolved: true` và `resolved_by`. `$DISCUSSION_ID` là chuỗi hex 40 ký tự lấy từ `GET projects/$P/merge_requests/1/discussions`. Trả lời vào thread: `POST .../discussions/$DISCUSSION_ID/notes -f body=...`.

## Bảng đối chiếu

### Board và trạng thái card

| GitHub (super-board đang dùng) | GitLab CE Free | Khoảng trống, khác ngữ nghĩa | Nguồn |
|---|---|---|---|
| Một Project v2 làm board | Issue board cấp project. Tạo được nhiều board trong một project. | Project mới chưa có board nào qua API (`GET projects/$P/boards` trả `[]`); phải tạo. Board thuộc về một project, không gom issue từ nhiều repo như Projects v2. | Đã thử: `POST projects/$P/boards -f name=super-board`, gọi hai lần với hai tên, được ID 1 và 2 |
| Board cấp tổ chức | Board cấp group | `POST groups/sandbox%2Fteam/boards` trả 404 trên CE. Tài liệu nói Free có đúng một board cho mỗi group, tạo qua giao diện. | Đã thử (404); [tài liệu](https://docs.gitlab.com/user/project/issue_board/) |
| Field Status với 7 option | Một list theo label cho mỗi cột | Mỗi label chỉ có một list trên một board (tạo trùng bị từ chối: `Label has already been taken`). Thứ tự cột là `position` của list. | Đã thử: `POST projects/$P/boards/1/lists -F label_id=<id>` |
| Không có | List Open và Closed mặc định | Luôn có, không cần tạo. Open chứa issue mở không mang label của list nào. Closed chứa mọi issue đã đóng, **kể cả issue còn mang label trạng thái cũ**. | Đã thử: GraphQL `project.board.lists` trả `listType: backlog` và `closed`; issue 1 đã đóng vẫn có `status::building` và chỉ hiện ở Closed |
| List theo assignee, milestone | Không có ở Free | `POST .../lists -F assignee_id=1` trả 400 `label_id is missing`. | Đã thử; tài liệu ghi Premium |
| `updateProjectV2ItemFieldValue` | `PUT projects/$P/issues/:iid` với `add_labels` và `remove_labels` | Xem dòng scoped label. | Đã thử (lời gọi ở trên) |
| Option của single-select loại trừ nhau | Scoped label `status::x` | **Label có `::` tạo được, nhưng CE không ép loại trừ.** `add_labels=status::ready` lên issue đang có `status::backlog` cho ra cả hai label. Tính loại trừ là Premium. | Đã thử; [tài liệu](https://docs.gitlab.com/user/project/labels/) ghi Scoped labels là Premium, Ultimate |
| Trường Status | Status của work item (18.2 trở lên) | **Không có ở Free.** Schema GraphQL của CE không có kiểu `WorkItemWidgetStatus`, và danh sách widget của issue không có `STATUS`. | Đã thử: query `... on WorkItemWidgetStatus` trả lỗi `No such type`; [tài liệu](https://docs.gitlab.com/user/work_items/status/) ghi Premium, Ultimate |
| Đọc cả board trong một query GraphQL | GraphQL `project(fullPath).board(id).lists.nodes.issues`, hoặc REST `GET projects/$P/issues?labels=status::x&state=opened` cho từng cột | Một query lấy được mọi list kèm issue. Cần phân trang riêng cho từng list. | Đã thử cả hai |
| Lịch sử đổi Status của item | `GET projects/$P/issues/:iid/resource_label_events` | Có đủ `add`, `remove`, người làm, thời điểm cho từng label. Đầy đủ hơn GitHub. | Đã thử |
| Thứ tự card trong cột | `PUT projects/$P/issues/:iid/reorder -F move_after_id=<id>` | Thứ tự là toàn cục theo issue, không theo từng board. | Đã thử (trả 200) |

### Issue

| GitHub | GitLab CE Free | Khoảng trống, khác ngữ nghĩa | Nguồn |
|---|---|---|---|
| Tạo, comment, gắn label | `POST projects/$P/issues`, `POST .../issues/:iid/notes`, `add_labels` | `web_url` của issue có dạng `.../-/work_items/<iid>`, không phải `.../-/issues/<iid>`. Regex đọc URL issue phải nhận cả hai dạng. | Đã thử |
| Nhiều assignee; thêm assignee là phép cộng | **Chỉ một assignee** | Gửi hai ID thì API giữ ID đầu và bỏ ID sau, vẫn trả 200, không báo lỗi. Gán người mới **ghi đè** người cũ. Khóa nhận việc trở thành "người ghi sau thắng": phải đọc lại để biết mình có giữ khóa không. | Đã thử: `PUT projects/$P/issues/1?assignee_ids[]=2&assignee_ids[]=3` cho ra một assignee; [tài liệu](https://docs.gitlab.com/user/project/issues/multiple_assignees_for_issues/) ghi nhiều assignee là Premium |
| Gán cho tài khoản bot | Gán được cho bot user của project access token | Bot tự gán cho mình bằng token của nó, ở quyền Developer. Username có dạng `project_2_bot_<hex>`, `bot: true`. | Đã thử |
| Lọc theo assignee | `GET projects/$P/issues?assignee_id=<id>` hoặc `assignee_username=`; `assignee_id=None` cho issue chưa ai nhận | Bỏ gán: `PUT ...?assignee_ids=` (giá trị rỗng). | Đã thử |
| Phụ thuộc (super-board tự phân tích `## Blocked by`) | Link `relates_to` | `blocks` và `is_blocked_by` trả 400 `link_type does not have a valid value` trên CE. Cách phân tích thân issue hiện tại vẫn là đường duy nhất. | Đã thử: `POST projects/$P/issues/2/links -F target_project_id=$P -F target_issue_iid=3 -f link_type=relates_to` chạy được, hai kiểu kia 400; [tài liệu](https://docs.gitlab.com/user/work_items/linked_items/) ghi Blocked items là Premium |
| `stateReason` (`completed`, `not planned`) | **Không có lý do đóng** | Issue chỉ có `opened` và `closed`. Gửi `state_reason=not_planned` bị bỏ qua lặng lẽ, response không có trường này. Thứ gần nhất: đóng vì trùng (`/duplicate #N` trong note, đọc lại qua GraphQL `workItems.duplicatedToWorkItemUrl`) và `moved_to_id`. Phân biệt "xong" với "không làm" cần label hoặc note riêng. | Đã thử |
| Ai đóng, khi nào | `closed_by`, `closed_at`, và `GET .../issues/:iid/resource_state_events` | State event ghi cả `source_merge_request_id` khi issue đóng do merge. | Đã thử |
| Issue đóng khi PR merge (`Closes #N`) | Cùng cú pháp trong mô tả merge request | Chạy khi merge vào nhánh mặc định và project bật `autoclose_referenced_issues` (mặc định bật). Issue đóng trong vòng vài giây sau merge, `closed_by` là người bấm merge. **Label trạng thái không đổi**: issue đóng vẫn mang `status::building`. | Đã thử với `Closes #1`, `Closes #2`, `Fixes #4`; [tài liệu](https://docs.gitlab.com/user/project/issues/managing_issues/) |
| `closingIssuesReferences` | `GET projects/$P/merge_requests/:iid/closes_issues` | Chiều ngược: `GET projects/$P/issues/:iid/closed_by` và `.../related_merge_requests`. | Đã thử |
| Lịch sử đầy đủ của issue | `GET .../issues/:iid/notes?sort=asc` | Trả cả note hệ thống (`system: true`: gán, nhắc đến, đánh dấu trùng) lẫn comment. Lọc theo `system` nếu chỉ cần comment. | Đã thử |
| Phân trang | Header `X-Total`, `X-Next-Page`, `Link` | `per_page` tối đa 100 theo tài liệu. | Đã thử (header); tài liệu (giới hạn 100) |
| Trường Premium: weight, epic, iteration, health | Không có | `PUT ... -F weight=3` trả 400; response issue không có các trường này. super-board không dùng. | Đã thử |

### Merge request

| GitHub | GitLab CE Free | Khoảng trống, khác ngữ nghĩa | Nguồn |
|---|---|---|---|
| PR draft | Tiêu đề bắt đầu bằng `Draft:` | Draft là tiền tố tiêu đề, không phải trường riêng. Response có `draft: true`. Merge khi còn draft trả 405. | Đã thử |
| `gh pr ready` | `glab mr update <iid> --ready`, hoặc `PUT` tiêu đề bỏ tiền tố | Developer làm được trên merge request của mình. | Đã thử cả hai |
| `gh pr merge --squash` ra **một** commit trên nhánh đích | `squash=true` | **Với `merge_method: merge` (mặc định của project) kết quả là hai commit**: commit squash và một merge commit. Muốn một commit thì project phải đặt `merge_method: ff`. Khi đó nhánh nguồn phải nằm trên đầu nhánh đích, nếu không merge trả 405 và phải gọi `PUT .../merge_requests/:iid/rebase` trước. **Rebase đổi SHA của head**, nên SHA đã kiểm duyệt trước rebase không còn dùng làm khóa được. | Đã thử cả hai chế độ |
| Thông điệp commit squash | `squash_commit_message` | Không truyền thì dùng tiêu đề merge request, kể cả khi nhánh chỉ có một commit. Author là tác giả merge request, committer là người merge. | Đã thử |
| `--delete-branch` | `should_remove_source_branch=true` | Project mặc định đã bật `remove_source_branch_after_merge`. | Đã thử |
| `--match-head-commit` | Tham số `sha` | Sai SHA trả 409 kèm SHA thật. | Đã thử |
| Lỗi merge | 401, 405, 409, 422 | **Thiếu quyền merge trả 401**, không phải 403. Merge request chưa sẵn sàng (draft, thread chưa resolve, pipeline chưa xong, cần rebase) trả 405 không kèm lý do; lý do nằm ở `detailed_merge_status`. | Đã thử 401, 405, 409; [tài liệu](https://docs.gitlab.com/api/merge_requests/) cho 422 |
| `mergeable`, `mergeStateStatus` | `detailed_merge_status` | Tính bất đồng bộ: ngay sau khi tạo hoặc push là `preparing`, `checking`, `unchecked`. Phải đợi rồi đọc lại. Giá trị đã thấy: `draft_status`, `discussions_not_resolved`, `ci_still_running`, `ci_must_pass`, `mergeable`, `not_open`. **`mergeable` không tính đến quyền của người gọi**; đọc thêm `user.can_merge`. | Đã thử |
| Review phê duyệt | `POST .../merge_requests/:iid/approve` (nhận `sha` tùy chọn), đọc ở `GET .../approvals` | Approval là **tùy chọn**, không chặn merge. Không có số lượng yêu cầu: `approval_rules`, `approval_state` và `projects/$P/approvals` đều trả 404. **Tác giả tự approve được.** Approval không bị xóa khi có commit mới. `approved` là true khi có ít nhất một approval. | Đã thử; [tài liệu](https://docs.gitlab.com/user/project/merge_requests/approvals/) ghi required approvals là Premium |
| Nhiều reviewer | Một reviewer | Gửi `reviewer_ids=[1,3]` thì chỉ giữ một, không báo lỗi. | Đã thử |
| Review comment, `reviewThreads` | Discussions | `GET .../merge_requests/:iid/discussions`, hoặc GraphQL `mergeRequest.discussions` với `resolvable`, `resolved`, `resolvedBy`, `notes.position`. Thread chung tạo bằng `POST .../discussions -f body=...` cũng resolve được. Comment thường (`POST .../notes`) có `resolvable: false`. | Đã thử |
| Comment theo dòng | `POST .../discussions` với `position` | Cần đủ `base_sha`, `start_sha`, `head_sha` (lấy từ `diff_refs` của merge request), `position_type: text`, `new_path`, `old_path`, `new_line`. Phải gửi thân JSON qua `--input`. | Đã thử |
| `resolveReviewThread` | `PUT .../discussions/:id?resolved=true` | Lời gọi ở trên. | Đã thử |
| Bắt buộc resolve hết thread | Thiết lập project `only_allow_merge_if_all_discussions_are_resolved` | Có ở Free, mặc định tắt. Khi bật: merge trả 405, `detailed_merge_status` là `discussions_not_resolved`. `blocking_discussions_resolved` chỉ có nghĩa khi thiết lập này bật. | Đã thử |
| Checks, commit status | `POST projects/$P/statuses/:sha -f state=... -f name=... -f ref=<nhánh>` | Tạo một pipeline nguồn `external`, hiện ở `head_pipeline.status` của merge request. Không cần runner. | Đã thử với `running` rồi `success` |
| Required status checks | Thiết lập project `only_allow_merge_if_pipeline_succeeds` | Có ở Free, mặc định tắt. Khi bật: pipeline đang chạy cho `ci_still_running`; **merge request không có pipeline nào bị chặn với `ci_must_pass`**. | Đã thử |
| Sửa thân PR | `PUT projects/$P/merge_requests/:iid -f description=...` | Tương đương. | Đã thử |
| Liệt kê PR | `GET projects/$P/merge_requests?state=merged&order_by=updated_at`, `?source_branch=...&state=all` | Mỗi merge request có `merged_at`, `squash_commit_sha`, `merge_commit_sha`. | Đã thử |
| Diff của PR | `GET .../merge_requests/:iid/diffs` | Trả mảng theo file. | Đã thử |
| Auto-merge | `auto_merge=true` trên lời gọi merge | super-board không dùng. | [Tài liệu](https://docs.gitlab.com/api/merge_requests/) |

### Quyền và protected branch

| GitHub | GitLab CE Free | Khoảng trống, khác ngữ nghĩa | Nguồn |
|---|---|---|---|
| Quyền collaborator (`read`, `write`, `maintain`, `admin`) | `GET projects/$P/members/all/:user_id` trả `access_level` | Số: 30 Developer, 40 Maintainer, 50 Owner. `members/all` tính cả quyền thừa kế từ group. Gần đúng: `write` là Developer, `maintain` và `admin` là Maintainer, Owner. | Đã thử (bot 30, root 50) |
| Branch protection | Nhánh mặc định được bảo vệ sẵn: push và merge chỉ cho Maintainers | **Developer không merge được vào `main` theo mặc định.** Bot ở quyền Developer tạo nhánh, push, mở merge request, comment, approve, đổi label, tự gán được, nhưng merge trả 401 và `user.can_merge` là false. | Đã thử |
| Cho bot merge | Đặt lại protected branch với `merge_access_level=30` | Sau đó Developer merge được, và push thẳng vào `main` vẫn bị chặn. Lựa chọn còn lại là cấp Maintainer cho bot. | Đã thử: `DELETE projects/$P/protected_branches/main` rồi `POST projects/$P/protected_branches -f name=main -F merge_access_level=30 -F push_access_level=40` |
| Cho phép theo từng user | Không có ở Free | Chỉ chọn được theo vai trò. | [Tài liệu](https://docs.gitlab.com/user/project/repository/branches/protected/) |

### Đường dẫn và định danh

| GitHub | GitLab CE Free | Khoảng trống, khác ngữ nghĩa | Nguồn |
|---|---|---|---|
| `owner/name` | Đường dẫn nhiều cấp `sandbox/team/t01-capabilities` | REST nhận ID số (`projects/2`) hoặc đường dẫn mã hóa URL (`projects/sandbox%2Fteam%2Ft01-capabilities`). Đường dẫn không mã hóa trả 404. | Đã thử cả ba |
| | GraphQL | `project(fullPath: "sandbox/team/t01-capabilities")`, không mã hóa. | Đã thử |
| `{owner}/{repo}` trong `gh api` | `glab api "projects/:fullpath"` và `projects/:id` | `glab` tự điền và mã hóa từ repo hiện tại hoặc `-R`. | Đã thử |
| Số issue, số PR | `iid` | `id` là ID toàn instance, `iid` là số trong project. API theo project dùng `iid`. Issue và merge request đánh số riêng: cùng project có cả issue 1 và merge request 1. Tham chiếu viết `#1` và `!1`. | Đã thử |
| Node ID GraphQL | Global ID `gid://gitlab/Board/1` | Dựng được từ ID số, không cần cache ID như Projects v2. | Đã thử |

## Những khoảng trống quan trọng nhất cho thiết kế

1. **Trạng thái card không tự loại trừ.** Free không có trường Status và không ép scoped label. Mọi lần chuyển cột phải gửi `add_labels` và `remove_labels` trong một request, và mã đọc board phải xử lý được issue mang hai label trạng thái hoặc không mang label nào.
2. **Issue đóng giữ label trạng thái cũ.** Merge đóng issue nhưng không đổi label. Cần quyết định cột Done là label `status::done`, là list Closed, hay cả hai.
3. **Một assignee, ghi đè lặng lẽ.** Khóa nhận việc bằng assignee không còn an toàn theo kiểu cộng dồn của GitHub. Cần bước đọc lại sau khi gán, hoặc một cơ chế khóa khác.
4. **Squash không mặc định ra một commit.** Phải chọn giữa `merge_method: merge` (hai commit, không cần rebase) và `ff` (một commit, phải rebase, và rebase đổi SHA đã kiểm duyệt).
5. **Approval không chặn được gì.** Không có approval bắt buộc, tác giả tự approve được, approval không mất khi có commit mới. Cổng phê duyệt phải do super-board tự kiểm, kèm SHA.
6. **Bot Developer không merge được vào nhánh mặc định.** Onboard phải nới protected branch hoặc cấp Maintainer. Lỗi thiếu quyền là 401, dễ nhầm với token hỏng.
7. **Không có lý do đóng và không có link `blocks`.** `not planned` cần quy ước riêng. Phụ thuộc tiếp tục dựa vào phân tích thân issue.
8. **Trạng thái merge là bất đồng bộ và 405 không nói lý do.** Cổng merge phải đợi `detailed_merge_status` ổn định, đọc `user.can_merge`, rồi mới gọi merge.
9. **URL issue là `/-/work_items/N`.** Mọi regex và mẫu URL phải theo dạng này.

## Ghi chú về `glab` gặp trong lúc thử

Thuộc phạm vi ticket 02, ghi lại để khỏi mất:

- `glab api -f "scopes[]=api"` bị từ chối: tên trường có ngoặc vuông không dùng được trong thân JSON. Dùng `-F 'scopes=["api"]'`, đặt tham số mảng vào query string, hoặc `--input`.
- Query GraphQL bắt đầu bằng `{ __type ...` hoặc `query { __type ...` trả về toàn bộ schema thay vì kết quả của query. Chưa tìm nguyên nhân.
- Khi lỗi, `glab api` in thân JSON rồi nối thêm `glab: ... (HTTP 4xx)` vào cùng luồng, nên output không còn là JSON hợp lệ.
