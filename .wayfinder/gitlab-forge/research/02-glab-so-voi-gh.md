# `glab` 1.141 so với các lệnh `gh` mà super-board gọi

Ticket: [02-glab-so-voi-gh](../tickets/02-glab-so-voi-gh.md). Ngày thử: 2026-12-26.

**Nguồn:**

- **[thử]**: chạy thật `glab` 1.141.0 (891223a45) với GitLab CE 19.7.0 tại `http://localhost:8929`, project `sandbox/team/t02-glab` (id 4, còn để nguyên). Chạy bằng `root` và bằng bốn project access token (Reporter/Developer/Maintainer, scope `api` hoặc `read_api`; đã thu hồi sau khi thử).
- **[help]**: `glab <lệnh> --help` của bản 1.141.0.
- **[release]**: ghi chú phát hành tại `https://gitlab.com/gitlab-org/cli/-/releases` (đọc qua API releases công khai).
- **[docs]**: tài liệu GitLab, chưa chạy thử. Chỗ nào chỉ có nguồn này thì ghi rõ.

**Giới hạn của lượt thử:**

- Hook của máy chặn `git push`, nên nhánh và commit được tạo bằng `POST projects/:id/repository/commits`. **Chưa thử** đẩy code qua HTTP bằng credential helper của `glab`; `git clone` qua helper thì đã thử.
- Chưa thử `glab repo create` (không được đụng project khác), chứng chỉ tự ký (instance chạy HTTP), và personal access token của user thường (chỉ thử project access token).

## Kết luận ngắn

1. Mọi thao tác issue, label, merge request và comment mà super-board dùng đều có lệnh `glab` tương ứng. Riêng board, quyền thành viên, lịch sử đầy đủ, số dòng thêm/bớt và danh sách file của MR thì phải đi qua `glab api`.
2. JSON của `glab` là payload REST của GitLab, **không chọn field được** như `gh --json a,b`. Tên field khác hẳn (`iid`, `description`, `sha`, `source_branch`, `state: opened|closed|merged`). Lớp forge phải tự chuẩn hóa.
3. `glab` không có `--slurp` và không có `--limit`. Lệnh `list` chỉ lấy một trang, tối đa 100. Muốn lấy hết phải dùng `glab api --paginate`.
4. `glab api graphql --paginate` dừng sớm và không báo lỗi nếu trong response có một `pageInfo` lồng bên trong đứng trước `pageInfo` ngoài cùng.
5. Instance HTTP cần `api_protocol=http`. Viết `GITLAB_HOST=http://...` **không** đổi giao thức.
6. Remote SSH ở cổng khác (ở đây `localhost:2224`) không khớp host đã đăng nhập (`localhost:8929`); `glab` báo không tìm thấy host.
7. Trên CE Free, issue chỉ có một assignee. `glab issue update -a +user` in "✓ assigned" và trả exit 0 dù không gán được.

## Bảng `gh` → `glab`

Quy ước: trong repo có remote trỏ về host đã đăng nhập thì bỏ `-R`. `:id` và `:fullpath` là placeholder của `glab api`, được thay bằng đường dẫn project đã URL-encode (`sandbox%2Fteam%2Ft02-glab`).

### Issue

| `gh` (nơi gọi) | `glab` | JSON, phân trang, khác biệt | Nguồn |
|---|---|---|---|
| `gh issue view N --json number,title,body` | `glab issue view N -F json --jq '{iid,title,description}'` | Không chọn field; luôn trả cả object REST. `number`→`iid`, `body`→`description`, `url`→`web_url`. Nhận cả URL `/-/issues/N` và `/-/work_items/N`. | thử |
| `gh issue view N --json state -q .state` | `glab issue view N -F json --jq .state` | Giá trị `opened`/`closed` (GitHub: `OPEN`/`CLOSED`). | thử |
| `gh issue view N --json labels` | `glab issue view N -F json --jq .labels` | Mảng chuỗi tên label, không phải mảng object. | thử |
| `gh issue view N --json comments` | `glab api 'projects/:id/issues/N/notes?per_page=100&sort=asc' --paginate` | `glab issue view N --comments -F json` có thêm khóa `Notes` nhưng chỉ một trang (`-P`, mặc định 20). Note hệ thống (`system: true`, ví dụ "assigned to @x") nằm lẫn trong danh sách, phải lọc. | thử |
| `gh api repos/{o}/{r}/issues/N/comments --paginate --slurp` | `glab api 'projects/:id/issues/N/notes?per_page=100&sort=asc' --paginate \| jq -s add` | Không có `--slurp`. Mỗi trang in ra một mảng JSON nối liền nhau; gộp bằng `jq -s add` hoặc dùng `--output ndjson`. | thử |
| `gh issue list --state open\|closed --limit 100 --json ...` | `glab issue list -O json -P 100` (mở), thêm `-c` (đóng) hoặc `-A` (tất cả) | Cờ JSON ở đây là `-O/--output`, không phải `-F`. Một trang, tối đa 100 (gửi `per_page=300` thì server vẫn trả 100). Không có `--limit`. | thử |
| `gh issue list --limit 300` (`super-collect`) | `glab api 'projects/:id/issues?state=opened&per_page=100' --paginate` | Bắt buộc dùng `api` khi cần quá 100. | thử |
| `gh issue list --assignee X` | `glab issue list -a X -O json` | Nhận `@me`, `@none`, `@any`. | thử |
| `gh issue list --json stateReason` | Không có | GitLab không có lý do đóng. Field GraphQL gần nhất là `closedAsDuplicateOf`. | thử (REST và GraphQL không có field này) |
| `gh issue create --title --body-file --label --assignee` | `glab issue create -t T --description-file F -l a,b -a user -y` | Không có đầu ra JSON; in URL dạng `.../-/work_items/N` (**không phải** `/-/issues/N`). Cần `iid` chắc chắn thì dùng `glab api -X POST 'projects/:id/issues' -f title=.. -f description=.. -f labels=a,b --jq .iid`. | thử |
| `gh issue comment N --body B` | `glab issue note N -m B` hoặc đưa thân qua stdin | In URL `...#note_<id>`. Đọc stdin có từ 1.127. | thử |
| Sửa comment (`gh api -X PATCH .../issues/comments/<id>`) | `glab issue note update N <note-id> -m B` (EXPERIMENTAL) hoặc `glab api -X PUT 'projects/:id/issues/N/notes/<id>' -f body=..` | Sửa note cần cả `iid` của issue lẫn id của note. | help (lệnh con), docs (REST) |
| `gh issue edit N --add-label L` | `glab issue update N -l L` | Label chưa tồn tại sẽ **được tạo ngầm** (`gh` thì báo lỗi). | thử |
| `gh issue edit N --remove-label L` | `glab issue update N -u L` | | thử |
| Đổi cột bằng label trong một lần gọi | `glab api -X PUT 'projects/:id/issues/N' -f add_labels=A -f remove_labels=B` | Một request, thay thế trọn vẹn. | thử |
| `gh issue edit N --add-assignee U` | `glab issue update N -a +U` | Xem mục "Assignee trên CE Free" bên dưới. `glab` đọc assignee hiện tại rồi ghi lại, không nguyên tử. | thử |
| `gh issue edit N --remove-assignee U` | `glab issue update N -a -U` (hoặc `--unassign` để bỏ hết) | Bỏ một user không được gán vẫn in "✓ unassigned" và exit 0. | thử |
| `gh issue close N` | `glab issue close N` | | thử |
| `gh issue close N --reason "not planned"` | `glab issue close N` cộng một label hoặc comment quy ước | Không có `--reason`. | help, thử |
| `gh issue delete` | `glab issue delete N` | | help |
| Lịch sử đầy đủ: `gh api graphql --paginate --slurp` với `repository.issues(states:[OPEN,CLOSED])` | `glab api graphql --paginate -f query='query($p:ID!,$endCursor:String){project(fullPath:$p){issues(first:100,after:$endCursor,state:all){pageInfo{hasNextPage endCursor} nodes{iid title description state closedAt labels(first:20){nodes{title}} notes(first:100){nodes{body system}}}}}}' -F p=:fullpath \| jq -s .` | Độ phức tạp đo được 48/300. `iid` là **chuỗi** trong GraphQL. `pageInfo` ngoài phải đứng trước `nodes`, và không được có `pageInfo` lồng (xem mục phân trang). | thử |

### Label

| `gh` | `glab` | Ghi chú | Nguồn |
|---|---|---|---|
| `gh label create N --color C --description D` | `glab label create -n N -c '#C' -d D` | Tên là cờ `-n`, không phải đối số. Màu cần dấu `#`. Trùng tên trả 409 và exit 1; không có `--force`. | thử |
| `gh label list` / `gh api repos/.../labels?per_page=100 --paginate --slurp` | `glab label list -F json -P 100` hoặc `glab api 'projects/:id/labels?per_page=100' --paginate \| jq -s add` | `label list` chỉ một trang. | thử |
| `gh label edit` | `glab label edit -l <label-id> -n <tên mới> -c ..` | Nhận **ID** của label, không nhận tên. | help |
| `gh label delete` | `glab label delete <tên>` | Không có `-y`; xóa ngay, không hỏi. | thử |

### Merge request (thay pull request)

| `gh` | `glab` | Ghi chú | Nguồn |
|---|---|---|---|
| `gh pr create --draft --base --head --title --body` | `glab mr create --draft -s <nhánh> -b <đích> -t T -d B -y` (hoặc `--description-file`) | In URL `.../-/merge_requests/N`. Không có đầu ra JSON. Tiêu đề được thêm tiền tố `Draft: `. Nhánh nguồn phải có sẵn trên server. | thử |
| `gh pr ready N` | `glab mr update N --ready` | | thử |
| `gh pr edit N --body` / `gh api -X PATCH repos/.../pulls/N --input -` | `glab mr update N --description-file -` hoặc `jq -n '{description:$b}' \| glab api -X PUT 'projects/:id/merge_requests/N' --input -` | REST dùng `PUT`, không phải `PATCH`. | thử |
| `gh pr view N --json headRefName,headRefOid` | `glab mr view N -F json --jq '"\(.source_branch) \(.sha)"'` | `headRefOid`→`sha`, `headRefName`→`source_branch`, `baseRefName`→`target_branch`. Đối số nhận cả số lẫn tên nhánh. | thử |
| `gh pr view N --json state,mergeCommit,headRefOid` | `glab mr view N -F json --jq '{state,merge_commit_sha,squash_commit_sha,sha}'` | `state`: `opened`/`closed`/`merged`. Chưa merge thì `merge_commit_sha` là chuỗi rỗng `""`, không phải `null`. Với `merge_method: merge` cộng squash, GitLab tạo **cả** squash commit lẫn merge commit. | thử |
| `gh pr view N --json labels,body` | `glab mr view N -F json --jq '{labels,description}'` | `labels` là mảng chuỗi. | thử |
| `gh pr view N --json files` | `glab api 'projects/:id/merge_requests/N/diffs?per_page=100' --paginate` | Mỗi phần tử có `new_path`, `old_path`, `new_file`, `deleted_file`, `renamed_file`. `mr view` không trả danh sách file. | thử |
| `gh pr view N --json additions,deletions,changedFiles` | `glab api graphql -f query='query($p:ID!,$iid:String!){project(fullPath:$p){mergeRequest(iid:$iid){diffStatsSummary{additions deletions fileCount} diffStats{path additions deletions}}}}' -F p=:fullpath -f iid=N` | REST chỉ có `changes_count`, và nó là **chuỗi** (`"2"`). Biến `iid` phải truyền bằng `-f`; `-F iid=1` thành số và bị từ chối. | thử |
| `gh pr view N --json comments` | `glab mr note list N -F json` (EXPERIMENTAL) hoặc `glab api 'projects/:id/merge_requests/N/notes' --paginate` | `note list` trả mảng discussion: `{id, individual_note, notes[]}`. Lọc bằng `--state unresolved`, `-t general\|diff\|system`. | thử |
| `gh pr view N --json baseRefName` | `glab mr view N -F json --jq .target_branch` | | thử |
| `gh pr list --state open --json number,headRefName,...` | `glab mr list -F json -P 100` | Một trang, tối đa 100. `--source-branch` để tìm theo nhánh. Không có `files` trong từng phần tử. | thử |
| `gh pr list --state merged --limit 100` | `glab mr list -M -F json -P 100` (`-c` đã đóng, `-A` tất cả) | | thử |
| `gh pr list --search Q` | `glab mr list --search Q -F json` | Chỉ tìm trong tiêu đề và mô tả, không có cú pháp truy vấn như GitHub. | thử |
| `gh pr diff N` | `glab mr diff N --raw` | Không có `--raw` thì đầu ra có định dạng màu. | thử |
| `gh pr comment N --body B` | `glab mr note create N -m B --resolvable=false` | `glab mr note N -m B` vẫn chạy nhưng in cảnh báo deprecated. `note create` mặc định tạo thread **resolvable**; `--unique` tránh đăng trùng. | thử |
| Review comment theo dòng (`POST /pulls/N/comments`) | `glab mr note create N --file <path> --line <n> -m B` | Đã tạo được diff note trên dòng mới. Trả lời thread: `--reply <discussion-id>`. | thử |
| Sửa review comment (`PATCH /pulls/comments/<id>`) | `glab mr note update N <note-id> -m B` | | thử |
| `resolveReviewThread` (GraphQL) | `glab mr note resolve N <discussion-id>` | Liệt kê thread chưa xử lý: `glab mr note list N --state unresolved -F json`. ID discussion là chuỗi hex 40 ký tự; nhận tiền tố từ 8 ký tự. | thử |
| `gh pr merge N --squash --delete-branch --match-head-commit SHA` | `glab mr merge N --squash --remove-source-branch --sha SHA --auto-merge=false -y` | SHA sai: HTTP 409 "SHA does not match HEAD of source branch", exit 1. MR đã merge: exit 1. Phải có `--auto-merge=false`, vì mặc định `glab` bật auto-merge khi có pipeline đang chạy. | thử |
| `gh pr merge --auto` | `glab mr merge N --auto-merge` | super-board hiện không dùng. | help |
| `closingIssuesReferences` (GraphQL) | `glab api 'projects/:id/merge_requests/N/closes_issues'` hoặc `glab mr issues N` | Đã thấy `Closes #1` trong mô tả trả về issue 1, và issue tự đóng khi merge. | thử |
| `gh pr checks` / `commits/<sha>/check-runs` | `glab ci status -b <nhánh>` hoặc `glab api 'projects/:id/pipelines?sha=<sha>'`; trong JSON của MR có `head_pipeline` và `detailed_merge_status` | Project thử không có CI: `ci status` exit 1 "no pipeline found", API trả `[]`. | thử (trường hợp không có pipeline) |
| Phê duyệt | `glab mr approve N`; đọc bằng `glab api 'projects/:id/merge_requests/N/approvals'` | Developer phê duyệt được trên CE. Trả `approved`, `approved_by[].user.username`. | thử |
| Khai thác PR đã merge kèm `reviews` và `reviewThreads` (`collect_prs.py`, GraphQL `search`) | `glab api graphql --paginate` với `project.mergeRequests(state:merged, sort:MERGED_AT_DESC){pageInfo{..} nodes{iid title webUrl mergedAt author{username} approvedBy{nodes{username}} discussions(first:50){nodes{resolved resolvable notes(first:20){nodes{body author{username} position{filePath newLine}}}}}}}` | Chạy được trên một project. Không có `search` xuyên repo như GitHub. Phải để ý giới hạn độ phức tạp 300. | thử |

### Board (thay Projects v2)

`glab` không có lệnh nào tương ứng `gh project *`. `glab issue board` chỉ có `create` và `view`, và `view` là giao diện tương tác: chạy không có terminal thì **treo** (đã treo đến hết 120 giây). Mọi thao tác board phải qua `glab api`. Mô hình board thuộc ticket 06; bảng này chỉ ghi lời gọi.

| `gh` | `glab api` | Ghi chú | Nguồn |
|---|---|---|---|
| `gh project list/view --format json` | `glab api 'projects/:id/boards'` | Trả `[{id, name, lists:[{id, label:{name}, position}]}]`. | thử |
| `gh project create` | `glab api -X POST 'projects/:id/boards' -f name=..` | Reporter trở lên đọc được; Developer tạo được list. | thử |
| `gh project field-list` (option của Status) | `glab api 'projects/:id/boards/<B>/lists'` | Mỗi cột là một list gắn với một label. | thử |
| `updateProjectV2Field` (ghi lại option) | `glab api -X POST 'projects/:id/boards/<B>/lists' -F label_id=<id>` | Label đã có cột thì báo "Label has already been taken". | thử |
| `gh project item-list` / đọc cả board bằng GraphQL | Từng cột: `glab api 'projects/:id/issues?labels=<label>&state=opened&per_page=100' --paginate`. Cả board: GraphQL `project.boards(first:5){nodes{lists(first:10){nodes{title listType label{title} issues(first:20){nodes{iid}}}}}}` | Truy vấn GraphQL không giới hạn `first` bị từ chối (độ phức tạp 610 > 300); có giới hạn thì 19. `listType`: `backlog`, `label`, `closed`. | thử |
| `gh project item-add` | Không cần | Issue nằm sẵn trên board của project; cột do label quyết định. | thử |
| `gh project item-edit` / `updateProjectV2ItemFieldValue` | `glab api -X PUT 'projects/:id/issues/N' -f add_labels=<cột mới> -f remove_labels=<cột cũ>` | Trên CE Free label dạng `a::b` **không** loại trừ nhau: thêm `status::building` thì `status::ready` vẫn còn. Phải tự bỏ label cũ. | thử |
| `gh project item-delete`, `item-create` | Không có tương đương trực tiếp | Bỏ khỏi board là bỏ label hoặc đóng issue. | docs |
| `updateProjectV2Collaborators` | `glab api -X POST 'projects/:id/members' -F user_id=.. -F access_level=30` | Board không có danh sách cộng tác viên riêng; quyền theo thành viên project. | docs |

### Repo, người dùng, quyền, hạn mức

| `gh` | `glab` | Ghi chú | Nguồn |
|---|---|---|---|
| `gh repo view --json nameWithOwner` | `glab repo view -F json --jq .path_with_namespace` | Trả `sandbox/team/t02-glab`, tức có thể nhiều hơn hai đoạn. | thử |
| `gh repo view --json owner -q .owner.login` | `glab repo view -F json --jq .namespace.full_path` | "Owner" là một namespace, có thể lồng nhau (`sandbox/team`). | thử |
| `gh repo view --json defaultBranchRef` | `glab repo view -F json --jq .default_branch` | | thử |
| `{owner}/{repo}` trong `gh api` | `:fullpath` hoặc `:id` | **Không** dùng `:namespace/:repo` hay `:group`: với nhóm lồng nhau `:namespace` chỉ là `team`, `:group` là `sandbox`, ghép lại trả 404. | thử |
| `gh repo create` | `glab repo create <path> -g <nhóm> --private` | | help |
| `gh api repos/.../collaborators/<login>/permission` | `glab api "projects/:id/members/all/<user_id>" --jq .access_level` | Cần **id số** của user: `glab api 'users?username=<tên>' --jq '.[0].id'`. Trả mức số: 20 Reporter, 30 Developer, 40 Maintainer, 50 Owner. | thử |
| `gh api repos/<o>/<r> --jq .permissions.push` | `glab api 'projects/:id' --jq .permissions` | Trả `{project_access, group_access}`; thành viên qua nhóm thì `project_access` là `null`. | thử |
| `gh api -X PUT .../collaborators/<bot> -f permission=push` | `glab api -X POST 'projects/:id/members' -F user_id=<id> -F access_level=30` | Thêm thẳng, không có bước chấp nhận lời mời như `user/repository_invitations`. | docs |
| `gh api users/<bot> --jq .node_id` | `glab api 'users?username=<bot>' --jq '.[0].id'` | | thử |
| `gh api graphql -f query='{viewer{login}}'` | `glab api user --jq .username` hoặc `glab api graphql -f query='{currentUser{username}}'` | Project access token trả user bot `project_<id>_bot_<hash>`, `bot: true`. | thử |
| `gh api rate_limit`, GraphQL `rateLimit` | **Không có** | `rate_limit` trả 404. Response không có header `RateLimit-*` trên instance mặc định. Chỉ có `queryComplexity{score limit}` cho từng truy vấn GraphQL (giới hạn đo được: 300). Thuộc ticket 03. | thử |
| Đăng ảnh (`pr-shots.sh`) | `glab mr note create N --attach <file> -m ..` (EXPERIMENTAL) hoặc `glab api -X POST 'projects/:id/uploads' --form 'file=@<path>'` | Upload trả `{markdown, full_path}`; markdown dán thẳng vào note được. | thử |

### Xác thực

| `gh` | `glab` | Ghi chú | Nguồn |
|---|---|---|---|
| `gh auth status` | `glab auth status --hostname <host> -F json` | JSON: `{hosts:[{host, state, user, token_source, api_protocol, api_endpoint}]}`. **Không liệt kê scope.** `--all` sẽ gọi cả `gitlab.com`. | thử |
| Kiểm scope (`gh auth status`, `refresh -s ...`) | `glab api personal_access_tokens/self --jq .scopes` | Dùng được cả với project access token. Không có lệnh tương đương `gh auth refresh -s`; muốn đổi scope phải tạo token mới. | thử |
| `gh auth login --with-token` | `glab auth login --hostname <host[:cổng]> --stdin --api-protocol http\|https --git-protocol http\|https\|ssh` | Đã thử với `--insecure-storage` trong `GLAB_CONFIG_DIR` riêng. Lần đăng nhập đầu tự đặt host mặc định. | thử |
| `gh auth switch` | Không có | Mỗi host chỉ lưu một danh tính. Đổi danh tính bằng `GITLAB_TOKEN` (ghi đè token đã lưu) hoặc `GLAB_CONFIG_DIR` riêng. | thử |

## Đầu ra JSON và phân trang

- **Cờ JSON không thống nhất.** `mr view/list`, `issue view`, `label list`, `repo view`, `auth status`, `mr note list` dùng `-F/--output json`. `issue list` dùng `-O/--output json` (ở đó `-F` là `--output-format`). `issue create`, `mr create`, `mr merge`, `issue update`, `issue note` không có đầu ra JSON. [help, thử]
- **`--jq`** có trên mọi lệnh có JSON (từ 1.100) và trên `glab api` (từ 1.139). Không cần cài `jq` để dùng cờ này. [thử, release]
- **`glab api --paginate` (REST):** đi theo header `Link`. Mặc định in các mảng nối liền nhau (`[..][..]`), không phải một JSON hợp lệ. Ba cách dùng đã thử: `| jq -s add`; `--output ndjson` (mỗi phần tử một dòng); `--jq '.[]...'` (áp cho từng trang). `--jq` không đi cùng `--output ndjson` được. Không có `--slurp`. [thử]
- **`per_page` tối đa 100.** Gửi 300 thì header `X-Per-Page` vẫn là 100. Header phân trang: `X-Total`, `X-Total-Pages`, `X-Next-Page`. [thử]
- **`glab api graphql --paginate`:** cần biến `$endCursor:String` và `pageInfo{hasNextPage endCursor}`. `glab` lấy `pageInfo` **đầu tiên** gặp trong response. Truy vấn có `notes{pageInfo{...}}` lồng trong `nodes` và đặt trước `pageInfo` ngoài chỉ trả một trang, exit 0. Đặt `pageInfo` ngoài lên trước `nodes` thì đủ trang. Mỗi trang là một object JSON riêng; gộp bằng `jq -s`. [thử]
- **Kiểu biến GraphQL:** `-F` đoán kiểu (số, bool, JSON); `-f` luôn là chuỗi. `iid` trong GraphQL là `String!`, nên phải dùng `-f iid=1`. Thân đầy đủ: `--input -` với `{query, variables}`. Mutation chạy được (`updateIssue`). [thử]
- **Giới hạn độ phức tạp GraphQL:** 300 với token đã xác thực; vượt thì lỗi "Query has complexity of N, which exceeds max complexity of 300". Luôn đặt `first:` cho mọi connection. [thử]
- **Lệnh tương tác:** đặt `GLAB_NO_PROMPT=1` và `NO_COLOR=1`, thêm `-y` cho `create`/`merge`. Tránh `glab issue board view`. [thử]

## Xác thực với instance tự host

**Đăng nhập lưu sẵn.** `glab auth login --hostname <host[:cổng]> --stdin --api-protocol http --git-protocol http`. Token mặc định vào keyring của hệ điều hành (từ 1.111); `--insecure-storage` thì ghi dạng thường vào `config.yml`. Trên macOS config nằm ở `~/Library/Application Support/glab-cli/config.yml`; đổi chỗ bằng `GLAB_CONFIG_DIR`. [thử]

**Chỉ dùng biến môi trường (config trống).** Kết quả thử với `GLAB_CONFIG_DIR` trống:

| Biến đặt | Kết quả |
|---|---|
| `GITLAB_HOST=localhost:8929` + `GITLAB_TOKEN` | Gọi `https://localhost:8929` → lỗi TLS |
| `GITLAB_HOST=http://localhost:8929` + `GITLAB_TOKEN` | Vẫn gọi `https://` → lỗi TLS |
| `GITLAB_HOST=localhost:8929` + `GITLAB_TOKEN` + `GLAB_API_PROTOCOL=http` | Chạy được (`API_PROTOCOL=http` cũng được) |
| Chỉ `GITLAB_TOKEN`, đứng trong clone có remote `localhost:8929` | 401: host của remote chưa có trong config nên token không được gửi tới đó |

- Token từ biến môi trường chỉ được gửi tới host nêu trong `GITLAB_HOST`/`GITLAB_REPO` và các host đã có trong config (từ 1.126). [help, thử, release]
- Thứ tự biến token: `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `OAUTH_TOKEN`. Biến host: `GITLAB_HOST`, `GITLAB_URI`, `GL_HOST`. Token trong biến môi trường ghi đè token đã lưu của host đó. [help; ghi đè: thử]

**Nhiều host.** Config giữ một khối cho mỗi host, kèm `api_protocol`, `git_protocol`, `token` riêng. Đã thử hai khối `gitlab.com` (chưa đăng nhập) và `127.0.0.1:8929` trong một config riêng. Khi đứng trong repo, host của remote thắng khóa `host` mặc định; `GITLAB_HOST` thắng cả hai và báo lỗi nếu không remote nào khớp. Mỗi host chỉ có một danh tính. [thử, help]

**`--hostname` không nhận cổng.** `glab api --hostname localhost:8929 ...` báo "invalid hostname"; `--hostname localhost` thì gọi cổng 443. Với cổng lạ phải dùng `GITLAB_HOST`, hoặc đứng trong repo, hoặc `-R` (với các lệnh không phải `api`). `glab auth login --hostname 127.0.0.1:8929` thì nhận cổng. [thử]

**HTTP và HTTPS.** Mặc định HTTPS. HTTP cần `api_protocol: http` trong khối host (`--api-protocol http` lúc đăng nhập) hoặc `GLAB_API_PROTOCOL=http`. [thử]

**Chứng chỉ tự ký.** Khóa theo host `ca_cert` (đường dẫn PEM; biến `GLAB_CA_CERT`) và `skip_tls_verify` (biến `GLAB_SKIP_TLS_VERIFY`; help ghi chỉ dùng khi phát triển). Đặt bằng `glab config set ca_cert <path> --host <host>`. mTLS có `client_cert`, `client_key`. GitLab đặt dưới thư mục con có khóa `subfolder`. [help; **chưa thử**]

**Git qua HTTP.** `glab auth login` không tự làm `git clone` chạy được: `glab repo clone` thất bại với "could not read Username". Chạy được khi dùng `glab` làm credential helper: `git -c credential.helper= -c 'credential.helper=!glab auth git-credential' clone <url>`. Cờ `--setup-git-credential-helper` lúc đăng nhập (từ 1.124) cấu hình việc này. [clone: thử; push và cờ setup: chưa thử]

## Suy ra project từ remote

- `glab` khớp **host[:cổng]** của URL remote với các host đã đăng nhập, rồi lấy toàn bộ phần đường dẫn làm project. Nhóm lồng nhau chạy đúng: `http://localhost:8929/sandbox/team/t02-glab.git` → `sandbox/team/t02-glab`. Có hay không có `.git`, `http` hay `https` đều được. [thử]
- **Host phải khớp từng ký tự.** Remote `http://127.0.0.1:8929/...` khi chỉ đăng nhập `localhost:8929`: lỗi "none of the git remotes ... point to a known GitLab host". [thử]
- **Remote SSH ở cổng khác thì hỏng.** `ssh://git@localhost:2224/...` và `git@localhost:...` cho host `localhost`, không khớp `localhost:8929`. `GITLAB_HOST=localhost:8929` không cứu được. Cách đã chạy được: `GITLAB_SSH_HOST=localhost` (tương đương khóa `ssh_host` theo host, hoặc `--ssh-hostname` lúc đăng nhập); `-R sandbox/team/t02-glab`; hoặc `GITLAB_REPO=sandbox/team/t02-glab`. `GITLAB_SSH_HOST=localhost:2224` (kèm cổng) thì không được. [thử]
- **Nhiều remote** (một GitHub, một GitLab): `glab` chọn remote khớp host đã biết. Khóa `remote_alias` chỉ định remote khi có nhiều remote GitLab. [chọn remote: thử; `remote_alias`: help]
- **Ngoài repo:** dùng khóa `host` mặc định trong config, hoặc `GITLAB_HOST`. `-R` nhận `GROUP/SUBGROUP/REPO` hoặc URL đầy đủ. [thử]
- **Placeholder của `glab api`:** `:fullpath` và `:id` → đường dẫn đã encode; `:repo` → tên project; `:namespace` → nhóm **cuối** (`team`); `:group` → nhóm **đầu** (`sandbox`); `:branch`; `:user`, `:username`. Trong biến GraphQL, `-F p=:fullpath` cho ra `sandbox/team/t02-glab`. Placeholder tự đặt: `--placeholder k=v` (từ 1.122). [thử, release]

## Assignee trên CE Free

Thử với hai bot (id 19 và 17) trên issue 3:

- Gán thay thế (`-a user`, `-a @me`) chạy đúng.
- `-a +user` khi issue đã có người: in "✓ assigned", exit 0, assignee **không đổi**. Gọi thẳng `PUT ... assignee_ids=[19,17]` cũng chỉ giữ 19.
- `-a +@me` in `✓ assigned "@@me"` và cũng không thêm.

Hệ quả: khóa nhận việc bằng assignee phải đọc lại sau khi ghi; không tin exit code. Thiết kế khóa thuộc ticket khác.

## Scope và vai trò tối thiểu

Thử bằng project access token; cột là vai trò và scope.

| Thao tác | Developer `read_api` | Reporter `api` | Developer `api` | Maintainer `api` |
|---|---|---|---|---|
| Đọc issue, MR, board, GraphQL, `personal_access_tokens/self` | được | được | được | được |
| Comment, tạo label, tạo issue, gán assignee | 403 `insufficient_scope` | được | được | được |
| Tạo nhánh và commit, tạo MR | 403 | 403 "not allowed to push" | được | được |
| Phê duyệt MR | chưa thử | chưa thử | được | chưa thử |
| Tạo cột board | chưa thử | chưa thử | được | chưa thử |
| Merge vào `main` (protected mặc định: push và merge mức 40) | không | không | "you do not have permission to merge" | được |

- **Scope tối thiểu là `api`.** `read_api` chỉ đủ cho các lệnh đọc (`status`, preflight). GitLab không có scope hẹp cho riêng issue hay board như `project`/`read:project` của GitHub.
- **Vai trò tối thiểu:** Developer cho lane tạo nhánh và MR; Maintainer cho danh tính chạy cổng merge, trừ khi hạ mức "Allowed to merge" của nhánh protected xuống Developer.
- Git qua HTTP: tài liệu GitLab ghi `write_repository` cho push. Scope `api` có đủ để push hay không thì **chưa thử**. [docs]
- `root` che lỗi thiếu quyền; bảng trên dùng token không phải admin.

## Phiên bản `glab` tối thiểu

Đề xuất: **yêu cầu `glab` ≥ 1.139.0**, kiểm chứng trên 1.141.0.

| Tính năng super-board cần | Có từ | Nguồn |
|---|---|---|
| `glab api --jq` | 1.139.0 (2026-12-14) | release |
| Khóa host và khóa theo host chỉ đọc từ config toàn cục | 1.139.0 | release |
| `issue note update` | 1.136.0 | release |
| Đọc thân note từ stdin | 1.127.0 | release |
| Token môi trường chỉ gửi tới host tin cậy | 1.126.0 | release |
| `--setup-git-credential-helper` | 1.124.0 | release |
| `auth status -F json`, `--placeholder` | 1.122.0 | release |
| Tên biến `GLAB_*` (ví dụ `GLAB_API_PROTOCOL`) | 1.118.0 | release |
| `--description-file` | 1.115.0 | release |
| `--jq` trên các lệnh có JSON; nhận URL `work_items` | 1.100.0 | release |
| `mr note update/delete` | 1.98.1 | release |
| `mr note create`, `--reply` | 1.93.0, 1.94.0 | release |
| `mr note list`, `mr note resolve` | 1.90.0 | release |
| JSON cho 18 lệnh | 1.89.0 | release |

- Nếu lớp forge tự pipe sang `jq` (repo đã phụ thuộc `jq`) và không dùng `glab api --jq`, sàn có thể hạ xuống 1.127.0.
- **Rủi ro về độ ổn định:** `glab` ra bản gần như hàng tuần (1.89 đến 1.141 trong chín tháng). `mr note`, `issue note update`, `work-items`, `--attach` đều gắn nhãn EXPERIMENTAL, và `glab mr note -m` đã bị deprecated trong khoảng đó. Đường `glab api` (REST v4, GraphQL) ổn định hơn các lệnh con mới.

## Thao tác không có lệnh con `glab` trực tiếp

Phải dùng `glab api`:

1. Toàn bộ board: liệt kê, tạo, cột, đọc thẻ, chuyển cột.
2. Chuyển cột nguyên tử (`add_labels` + `remove_labels` trong một `PUT`).
3. Lấy hết danh sách quá 100 phần tử (issue, MR, label, note).
4. Danh sách file của MR và số dòng thêm/bớt.
5. Quyền của một user trên project; thêm thành viên.
6. Lịch sử đầy đủ của issue kèm note trong một truy vấn (GraphQL).
7. Khai thác MR đã merge kèm discussion (GraphQL).
8. Tạo issue hoặc MR mà cần `iid` dạng JSON (lệnh `create` chỉ in URL).
9. Đọc scope của token.

Không có ở cả `glab` lẫn API của CE Free:

1. Hạn mức còn lại (`rate_limit`, `rateLimit`).
2. Lý do đóng issue (`stateReason`, `--reason "not planned"`).
3. Chọn field JSON kiểu `--json a,b` và `--slurp`.
4. Đổi tài khoản trên cùng host (`gh auth switch`) và thêm scope cho token đang có (`gh auth refresh -s`).
5. Nhiều assignee trên một issue.
6. Label `a::b` loại trừ nhau.
7. Tìm kiếm PR xuyên repo bằng cú pháp truy vấn.

## Câu hỏi mới

- **Push qua HTTP bằng token và credential helper của `glab`** chưa được thử vì hook chặn `git push`. Worker của super-board phải đẩy nhánh, nên cần một lượt thử riêng: scope nào đủ (`api` hay phải thêm `write_repository`), và `--setup-git-credential-helper` có đụng cấu hình git toàn cục của người dùng không.
- **Remote SSH khác cổng với HTTP** là cấu hình thường gặp ở instance tự host. Config của board có nên lưu thẳng `host` và `project path` thay vì suy từ remote không (liên quan ticket 08).
