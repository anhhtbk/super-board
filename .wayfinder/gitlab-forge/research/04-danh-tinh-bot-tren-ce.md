# Danh tính bot trên GitLab CE 19.7.0 (tier Free)

Trả lời ticket [04-danh-tinh-bot-tren-ce](../tickets/04-danh-tinh-bot-tren-ce.md). Thử ngày 2026-12-25/26 trên instance sandbox (`http://localhost:8929`, GitLab CE 19.7.0, `enterprise: false`, `plan: free`), trong project riêng `sandbox/team/t04-bot` (project id 3).

Mỗi phát biểu ghi **[đã thử]** (đã thử trên instance, kèm lời gọi API) hoặc **[tài liệu]** (theo tài liệu chính thức, kèm URL). Mọi kiểm tra quyền dùng chính token của bot hoặc của user thường qua header `PRIVATE-TOKEN`; `root` chỉ dùng để tạo và thu hồi.

## Tóm tắt

1. Project access token và group access token **dùng được** trên CE Free, tạo được qua API. Bot user sinh ra làm được mọi việc luồng claim và merge cần, miễn là token có role **Maintainer** (Developer không merge được vào `main` được bảo vệ mặc định).
2. Username của bot từ access token là `project_{id}_bot_{chuỗi ngẫu nhiên}`: **không đoán trước được**, ổn định qua rotate, nhưng **đổi hẳn khi tạo token mới**. Phải đọc từ `GET /user` rồi lưu vào `bot_identity`.
3. **Service account có trên CE Free** (bất ngờ so với giả định của ticket). Cho phép đặt `username` tùy ý, sống độc lập với token. Đây là phương án phù hợp nhất cho `bot_identity`.
4. Free chỉ cho **một assignee** mỗi issue, nên ngữ nghĩa khóa nhận việc khác GitHub: `PUT assignee_ids` và `/assign` **ghi đè** assignee đang có (cướp khóa). GraphQL `issueSetAssignees` với `operationMode: APPEND` thì không ghi đè, nhưng khi hai lời gọi chạy đồng thời issue lại có **hai** assignee.
5. Token bắt buộc có hạn, tối đa 365 ngày. Rotate giữ nguyên bot user; rotate không truyền `expires_at` cho hạn mặc định chỉ **một tuần**.

## Trả lời từng câu hỏi của ticket

### 1. Project access token và group access token có dùng được không, tạo qua UI hay API, ai được tạo?

| Phát biểu | Nguồn |
|---|---|
| Project access token tạo được trên CE Free. | **[đã thử]** `POST /projects/3/access_tokens` với `name`, `scopes=["api"]`, `access_level=30` hoặc `40`, `expires_at` → 201, token tiền tố `glpat-`. |
| Group access token tạo được trên CE Free. | **[đã thử]** `POST /groups/18/access_tokens` (nhóm con `sandbox/team/t04-grp` tạo riêng để thử) → 201, bot `group_18_bot_…`. |
| Trên Self-Managed cả hai loại "available with any license"; chỉ GitLab.com mới đòi Premium/Ultimate. | **[tài liệu]** <https://docs.gitlab.com/user/project/settings/project_access_tokens/>, <https://docs.gitlab.com/user/group/settings/group_access_tokens/> |
| Tạo được qua UI (Settings > Access tokens) lẫn API. | **[tài liệu]** hai URL trên; API: <https://docs.gitlab.com/api/project_access_tokens/>. Phần UI chưa thử. |
| Người tạo project token cần role Maintainer hoặc Owner của project. User thường role Developer bị từ chối, lên Maintainer thì tạo được, không cần admin. | **[đã thử]** bằng PAT của user thường `t04-regular-bot`: Developer → `400 User does not have permission to create project access token`; Maintainer → 201. |
| Không tạo được token có role cao hơn role của người tạo. | **[đã thử]** Maintainer xin `access_level=50` → `400 Access level of the token contains permissions not held by the creating user`. |
| Bot không tự tạo được project access token khác, kể cả khi là Maintainer. | **[đã thử]** `POST /projects/3/access_tokens` bằng token bot Maintainer → 400. Tài liệu API: "You must use a personal access token with this endpoint". |
| Group access token cần role Owner của nhóm. | **[tài liệu]** <https://docs.gitlab.com/user/group/settings/group_access_tokens/>. Chỉ thử bằng `root`. |
| Bot của group token chỉ thấy project trong nhóm đó. | **[đã thử]** token của nhóm 18 gọi `GET /projects/3/issues` (project anh em ngoài nhóm) → 404. |
| Owner của nhóm cấp cao nhất có thể tắt quyền tạo project/group access token cho cả nhóm. | **[tài liệu]** URL group access tokens ở trên. Chưa thử. |

### 2. Bot user có làm assignee, comment, tạo, approve và merge MR được không?

Thử bằng token của bot (project access token, scope `api`).

| Việc | Developer (30) | Maintainer (40) | Lời gọi |
|---|---|---|---|
| Được người khác gán làm assignee | được | được | `PUT /projects/3/issues/1?assignee_ids[]=<bot>` |
| Tự gán mình, là assignee duy nhất | được | được | `PUT /projects/3/issues/2` `assignee_ids[]=<bot>` |
| Tự bỏ gán | được | được | `PUT /projects/3/issues/2` `assignee_ids=` |
| Comment issue | được (201) | được | `POST /projects/3/issues/1/notes` |
| Tạo nhánh, commit qua API | được | được | `POST …/repository/branches`, `POST …/repository/files/<path>` |
| `git clone` qua HTTP bằng token | chưa thử | được | Basic auth, mật khẩu là token |
| Mở MR | được | được | `POST /projects/3/merge_requests` |
| Approve MR do chính mình mở | được (201) | được (201) | `POST /projects/3/merge_requests/1/approve` |
| Merge MR vào `main` | **không** (401) | được (200) | `PUT /projects/3/merge_requests/1/merge` |
| Push thẳng vào `main` | không (403) | được (201) | `POST …/repository/files/<path>` với `branch=main` |
| Tạo label, đọc board | chưa thử | được | `POST /projects/3/labels`, `GET /projects/3/boards` |

Tất cả **[đã thử]**. Ghi chú:

- Developer không merge được vì `main` được bảo vệ mặc định với "Allowed to merge: Maintainers". Nếu muốn bot chỉ là Developer thì phải nới branch protection; chưa thử hướng đó.
- Approve chạy được trên CE nhưng tier Free không có approval rule bắt buộc, nên approve chỉ mang tính ghi nhận. Bot tự approve MR của chính nó cũng được.
- `GET /user` bằng token bot trả về: `id`, `username: project_3_bot_d2b8b57fae12c0f0e055c7f332f79f6d`, `name: sb-bot-dev` (đúng tên token), `bot: true`, `state: active`, `email` và `commit_email` dạng `<username>@noreply.localhost`. Commit của bot mang tên token và email noreply đó.
- `GET /personal_access_tokens/self` trả về `scopes`, `expires_at`, `last_used_at` của chính token: dùng được để cảnh báo sắp hết hạn.
- Trong `GET /projects/3/users`, `name` của bot access token hiện là `****` với người gọi không phải admin (kể cả chính bot). Username vẫn hiện đầy đủ. So khớp phải theo `username`, không theo `name`.
- Bot đã bị khóa (token đã thu hồi) **vẫn gán được** làm assignee: user thường gọi `PUT /projects/3/issues/5` `assignee_ids[]=5` → thành công. Claim cũ của bot chết không tự biến mất.

### 3. Tên và username của bot có ổn định để so khớp làm khóa nhận việc không?

| Phát biểu | Nguồn |
|---|---|
| Username có dạng `project_{project_id}_bot_{32 ký tự hex ngẫu nhiên}`; group là `group_{group_id}_bot_{…}`. Không đoán trước được, phải đọc từ `GET /user` sau khi tạo. | **[đã thử]** + **[tài liệu]** <https://docs.gitlab.com/user/project/settings/project_access_tokens/> |
| `name` bằng tên token; hai token trùng tên vẫn ra hai bot user khác nhau. | **[đã thử]** hai token cùng tên `sb-bot-dev` → user id 5 và 6, username khác nhau. |
| Rotate **giữ nguyên** bot user và username. | **[đã thử]** `POST /personal_access_tokens/self/rotate`, `POST /projects/3/access_tokens/self/rotate`, và `root` gọi `POST /projects/3/access_tokens/<id>/rotate`: `user_id` và `username` không đổi qua cả ba. |
| Thu hồi rồi tạo token mới thì ra **bot user mới, username mới**. `bot_identity` cũ thành vô nghĩa. | **[đã thử]** mỗi lần `POST …/access_tokens` ra một `user_id` mới. |
| Thu hồi qua `DELETE /projects/3/access_tokens/<id>` thì bot chuyển `state: blocked` ngay. | **[đã thử]** |
| Bot và token bị xóa hẳn 30 ngày sau khi token cuối bị thu hồi hoặc hết hạn; đóng góp chuyển sang ghost user. | **[tài liệu]** URL trên. Setting trên instance: `inactive_resource_access_tokens_delete_after_days: 30` (**[đã thử]** `GET /application/settings`). |
| Admin đổi được username của bot; bot không tự đổi được. | **[đã thử]** `root` gọi `PUT /users/8` `username=sb-bot-renamed` → được; bot gọi `PUT /user` → 404. Cần quyền admin nên không dùng làm đường chính. |
| Bot không thể được thêm vào project hay nhóm khác. | **[tài liệu]** URL trên. Chưa thử. |

Kết luận: username ổn định **trong vòng đời của một bot user** (qua rotate), không ổn định qua "thu hồi rồi tạo lại". Nếu token hết hạn mà không kịp rotate thì phải tạo token mới, tức là đổi danh tính.

### 4. Hạn dùng token và cách xoay vòng

| Phát biểu | Nguồn |
|---|---|
| Bắt buộc có hạn: bỏ `expires_at` khi tạo project access token → `400 expires_at is missing`. | **[đã thử]** Setting `require_personal_access_token_expiry: true` (mặc định). |
| Hạn tối đa 365 ngày: xin 2028-02-01 → `400 Expiration date must be before 2027-12-25`. | **[đã thử]** |
| Admin có thể nới lên 400 ngày hoặc tắt bắt buộc hạn; đặt trần thấp hơn là tính năng Ultimate. | **[tài liệu]** <https://docs.gitlab.com/user/project/settings/project_access_tokens/> |
| Token hết hạn lúc nửa đêm UTC của ngày hết hạn. | **[tài liệu]** cùng URL. |
| Bot tự rotate được bằng `POST /personal_access_tokens/self/rotate` hoặc `POST /projects/:id/access_tokens/self/rotate` (scope `api` hoặc `self_rotate`). Token cũ chết ngay (401), token mới dùng được ngay. | **[đã thử]** |
| Bot gọi rotate theo **id số** của chính nó thì bị 401; phải dùng từ khóa `self`. | **[đã thử]** `POST /projects/3/access_tokens/7/rotate` bằng token bot → 401. |
| Rotate không truyền `expires_at` → hạn mới chỉ **một tuần**. Truyền `expires_at` thì theo giá trị đó. | **[đã thử]** hạn 2027-01-25 rotate ra 2027-01-01; truyền `expires_at=2027-03-01` thì ra đúng ngày đó. **[tài liệu]** <https://docs.gitlab.com/api/project_access_tokens/> |
| Người có role Maintainer (hoặc admin) rotate hộ bằng PAT scope `api`. | **[đã thử]** bằng `root`. |
| Rotate một token đã bị thu hồi thì mọi token còn sống cùng họ bị thu hồi theo (reuse detection). | **[tài liệu]** URL API trên. Chỉ thử dùng lại token cũ cho `GET /user`: token cũ 401, token mới vẫn sống. |
| Thu hồi: `DELETE /projects/:id/access_tokens/:token_id` (204), hoặc bot tự hủy bằng `DELETE /personal_access_tokens/self` (204). | **[đã thử]** |

### 5. Phương án thay thế

**Service account: có trên CE Free.**

| Phát biểu | Nguồn |
|---|---|
| Tạo được service account ở cả ba cấp trên CE 19.7.0. | **[đã thử]** `POST /service_accounts`, `POST /groups/3/service_accounts`, `POST /projects/3/service_accounts` đều 201. |
| Tier: Free, Premium, Ultimate. Có ở Free từ 18.11 (18.10 sau feature flag). Self-Managed Free giới hạn 100 service account cho cả instance. Không tốn seat. | **[tài liệu]** <https://docs.gitlab.com/user/profile/service_accounts/> |
| Đặt được `username` tùy ý lúc tạo. | **[đã thử]** `POST /projects/3/service_accounts` `name="Super Board Bot"` `username=t04-super-board-bot` → username đúng như yêu cầu. Không truyền thì ra `service_account_project_3_{hex}`. |
| Project service account do Maintainer của project tạo được, không cần admin; Developer bị 403. | **[đã thử]** bằng PAT của user thường. |
| Service account **không** tự là member: phải thêm vào project với role mong muốn. | **[đã thử]** `GET /projects/3/members/13` → 404; `POST /projects/3/members` `access_level=40` → được. |
| Token là PAT của service account, Maintainer tạo qua `POST /projects/3/service_accounts/<id>/personal_access_tokens`. Không truyền hạn → mặc định 365 ngày. | **[đã thử]** hạn trả về 2027-12-25. |
| Service account tự gán assignee, comment, mở, approve, merge MR được (role Maintainer). | **[đã thử]** issue #5, MR !3. |
| Tự rotate bằng `POST /personal_access_tokens/self/rotate`; danh tính không phụ thuộc token nên thu hồi rồi tạo PAT mới **vẫn giữ username**. | **[đã thử]** rotate; tạo thêm PAT thứ hai cho cùng user. |
| `GET /user` trả `bot: true`, `external: true`, `can_create_project: false`. `name` hiện đầy đủ với user thường (không bị `****`). | **[đã thử]** |
| Xóa: `DELETE /projects/3/service_accounts/<id>` → 204; user chuyển `blocked` và chờ xóa nền. | **[đã thử]** |

**User thường thứ hai.**

| Phát biểu | Nguồn |
|---|---|
| Admin tạo qua `POST /users` với `username`, `name`, `email`, `force_random_password=true`, `skip_confirmation=true` → user `active` ngay. | **[đã thử]** user `t04-regular-bot` (id 14). |
| Admin cấp PAT hộ qua `POST /users/14/personal_access_tokens`; rồi `POST /projects/3/members` để thêm vào project. | **[đã thử]** |
| User không tự tạo được PAT scope `api` qua API (`POST /user/personal_access_tokens` chỉ nhận scope hẹp như `k8s_proxy`). Không có admin thì người dùng phải đăng nhập UI để tạo PAT. | **[đã thử]** → `400 scopes does not have a valid value`. |
| Không có admin thì cần đăng ký qua UI; instance này bật `require_admin_approval_after_user_signup`, nên vẫn cần admin duyệt. | **[đã thử]** đọc `GET /application/settings`; luồng đăng ký UI chưa thử. |
| Làm được mọi việc như bot, quyền theo role (Developer không merge vào `main`, Maintainer merge được). | **[đã thử]** MR !4. |

## Bảng so sánh các phương án danh tính

Nhu cầu lấy từ `run-workflow.md` bước 3 (claim bằng assignee, tiếp tục chỉ khi assignees đúng bằng `[bot_identity]`) và luồng merge.

| Tiêu chí | Tài khoản của chính người dùng | Bot của project access token | User thường thứ hai | Service account (cấp project) |
|---|---|---|---|---|
| Có trên CE Free | có | có **[đã thử]** | có **[đã thử]** | có **[đã thử]** |
| Ai dựng được | sẵn có | Maintainer của project | admin (hoặc đăng ký UI + admin duyệt) | Maintainer của project |
| Dựng hoàn toàn qua API | không cần | được | chỉ khi có admin | được |
| Username đoán trước, tự chọn | có | **không** (hex ngẫu nhiên) | có | có (`username` lúc tạo) |
| Username giữ qua rotate | có | có | có | có |
| Username giữ khi tạo token mới | có | **không** (bot mới) | có | có |
| Làm assignee duy nhất | được | được | được | được |
| Comment, mở MR, approve | được | được | được | được |
| Merge vào `main` mặc định | theo role | cần Maintainer | cần Maintainer | cần Maintainer |
| Tách danh tính khỏi người dùng | **không** | có | có | có |
| Dùng được cho nhiều project | có | không (một project; group token thì một nhóm) | có, thêm member từng nơi | chỉ project tạo ra nó; cần rộng hơn thì dùng cấp group hoặc instance |
| Hạn token | tối đa 365 ngày | tối đa 365 ngày | tối đa 365 ngày | tối đa 365 ngày, mặc định 365 |
| Token chết thì sao | tạo PAT mới, cùng danh tính | bot bị khóa, 30 ngày sau bị xóa; **mất danh tính** | tạo PAT mới, cùng danh tính | tạo PAT mới, cùng danh tính |
| Tốn seat / giới hạn | không | không tốn seat | Free không tính seat | không tốn seat; tối đa 100 trên instance Free |
| Tên hiển thị với user thường | đầy đủ | `name` bị che `****` | đầy đủ | đầy đủ |

Nhận định: service account cấp project đáp ứng mọi dòng mà không cần admin. Bot của project access token cũng chạy được nhưng `bot_identity` phải đọc từ `GET /user` và sẽ hỏng nếu token bị để hết hạn. User thường thứ hai chỉ hợp lý khi có admin hỗ trợ.

## Phát hiện ngoài câu hỏi: ngữ nghĩa khóa assignee trên Free

Tier Free chỉ cho một assignee mỗi issue (**[tài liệu]** <https://docs.gitlab.com/user/project/issues/multiple_assignees_for_issues/>, badge Premium/Ultimate). Hệ quả với giao thức claim "thêm mình rồi đọc lại":

| Hành vi | Nguồn |
|---|---|
| `PUT /issues/:iid` với hai `assignee_ids[]` chỉ giữ id đầu tiên, không báo lỗi. | **[đã thử]** issue #3, #4. |
| `PUT assignee_ids[]=<mình>` trên issue đã có người nhận → **ghi đè**, người cũ mất khóa. | **[đã thử]** user thường ghi đè bot trên issue #1. |
| Quick action `/assign me` hoặc `/assign @user` cũng ghi đè. | **[đã thử]** `POST /issues/3/notes` body `/assign me`. |
| GraphQL `issueSetAssignees` với `operationMode: APPEND` trên issue đã có người nhận → **không đổi gì**, `errors: []`. Trên issue trống → gán được. `REMOVE` người không giữ khóa → không đổi gì. | **[đã thử]** issue #4, #6. |
| `glab issue update 4 --assignee +user` in "✓ assigned" nhưng assignee không đổi khi issue đã có người nhận. | **[đã thử]** glab 1.141.0. |
| Hai `APPEND` chạy **đồng thời** trên issue trống: 24/25 lần issue có **hai assignee** (vượt giới hạn Free), và response của mỗi bên chỉ liệt kê chính nó. Lần còn lại chỉ một bên thắng. | **[đã thử]** 25 issue "t04 race N", hai lời gọi `glab api graphql` song song. |

Ý nghĩa: `APPEND` rồi **đọc lại** và chỉ tiếp tục khi assignees đúng bằng `[bot_identity]` cho hành vi gần với GitHub (cả hai bên thua khi đụng nhau, vì đọc lại thấy hai người). Không được tin response của mutation, và không được dùng `PUT assignee_ids` để claim. Thử nghiệm đua mới ở mức 25 vòng với hai tiến trình; chưa thử khoảng trễ đọc lại cần thiết, cũng chưa thử đua giữa `APPEND` và `PUT`.

## Những gì để lại trên instance

- Project `sandbox/team/t04-bot` (id 3) với các issue, MR thử; nhóm con `sandbox/team/t04-grp` (id 18) và project `t04-grp-proj` (id 5) dùng để thử group access token.
- User thường `t04-regular-bot` (id 14, Maintainer của project 3) và service account `t04-super-board-bot` (id 13, Maintainer của project 3). Cả hai không còn token nào sống.
- Bot user id 8 đã bị `root` đổi username thành `sb-bot-renamed`; token của nó đã thu hồi.
- Mọi token tạo ra trong ticket này đã thu hồi: `GET /projects/3/access_tokens?state=active` và `GET /groups/18/access_tokens?state=active` trả về rỗng; không còn PAT sống nào của user 13, 14.
- Không đổi setting nào của instance. Ba service account thử đầu tiên (id 9, 10, 11) đã gọi xóa, đang ở trạng thái `blocked` chờ xóa nền; id 10 thuộc nhóm dùng chung `sandbox/team`.

## Chưa kiểm chứng

- Tạo token và service account qua UI.
- Hành vi khi token hết hạn tự nhiên (chỉ thử thu hồi).
- Bot Developer merge được không nếu nới branch protection.
- Giới hạn 100 service account và hành vi khi chạm trần.
- Sau `DELETE /personal_access_tokens/self`, bot id 8 vẫn `state: active` (khác với thu hồi qua endpoint của project là `blocked` ngay); chưa rõ có job nền khóa sau hay không.
