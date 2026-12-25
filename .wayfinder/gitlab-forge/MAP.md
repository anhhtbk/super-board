---
label: wayfinder:map
title: super-board hỗ trợ GitLab self-hosted tier Free
---

## Destination

Một **spec triển khai** đã chốt hết quyết định, để super-board chạy trên GitLab CE 19.7.0 self-managed (tier Free) song song với GitHub, chọn theo config của từng board, cho cả 9 skill. Spec đủ rõ để các session sau code theo mà không phải quyết định gì thêm.

## Notes

- **Lập kế hoạch, không code.** Map này kết thúc ở spec. Code sản phẩm thuộc về các session sau.
- **Từ ngữ:** *forge* là nơi chứa repo, issue và board (GitHub, GitLab). *Host* trong repo này đã có nghĩa là agent CLI (`claude`, `codex`, `opencode`); không dùng "host" để chỉ forge.
- **Ràng buộc đã chốt khi vẽ map:**
  - Cả hai forge cùng tồn tại; đường GitHub không được hỏng và `bash tests/run-safety.sh` phải giữ xanh.
  - Làm trên fork, nhưng thiết kế sao cho có thể gửi upstream (`EricTechPro/super-board`).
  - Phiên bản GitLab tối thiểu là CE 19.7.0. Lớp gọi chính là `glab`, tương đương vai trò của `gh`.
  - Board GitLab ở cấp project: một board cho một project, khớp mô hình một board một repo đang có.
  - Danh tính: hỗ trợ cả tài khoản của người dùng lẫn tài khoản bot, miễn là bot trên CE đủ quyền.
  - Phạm vi là cả 9 skill. Trang landing, GitHub Pages và release workflow của chính bộ kit ở lại GitHub.
- **Tài liệu nền, đọc trước khi nhận ticket:**
  - [Kiểm kê điểm ghép nối với GitHub](assets/github-coupling-inventory.md)
  - [Instance GitLab để kiểm chứng](assets/sandbox-instance.md)
- **Skill nên gọi:** `grilling` và `domain-modeling` cho ticket thảo luận; `research` cho ticket nghiên cứu; `codebase-design` khi bàn về đường nối forge.
- **Tracker:** local-markdown, quy ước ở [.wayfinder/README.md](../README.md). Xem frontier bằng `python3 .wayfinder/frontier.py gitlab-forge`.
- Mọi phát biểu về GitLab trong resolution phải ghi rõ là đã thử trên instance hay chỉ lấy từ tài liệu.

## Decisions so far

- [Dựng instance GitLab CE để kiểm chứng](tickets/00-dung-instance-gitlab-ce.md): GitLab CE 19.7.0 chạy cục bộ bằng Kiri tại `localhost:8929`, `glab` đã đăng nhập, có project thử trong nhóm lồng nhau.
- [GitLab CE 19.7 tier Free làm được gì so với những thứ super-board đang dùng](tickets/01-kha-nang-gitlab-ce-free.md): cột phải là label và CE không ép loại trừ; chỉ một assignee và gán mới ghi đè; approval không chặn merge; squash một commit đòi `ff` cộng rebase; thiếu hẳn link `blocks` và lý do đóng.
- [glab làm được gì so với các lệnh gh mà super-board gọi](tickets/02-glab-so-voi-gh.md): issue, label, merge request, comment, thread và merge khóa SHA có lệnh `glab` trực tiếp; board, quyền thành viên, diff và danh sách dài phải qua `glab api`; JSON là payload REST thô; nhiều bẫy về host, cổng và nhóm lồng nhau.
- [Giới hạn tốc độ trên GitLab self-managed hoạt động thế nào](tickets/03-gioi-han-toc-do-gitlab.md): mặc định không có quota theo giờ và không có header hạn mức; thứ chặn thật là giới hạn theo hành động mỗi phút (search 30, tạo issue 300, tạo note 300), báo bằng `429` kèm `Retry-After`.
- [Tài khoản bot trên GitLab CE: project access token có đủ dùng không](tickets/04-danh-tinh-bot-tren-ce.md): bot đủ quyền trên CE Free; service account có ở Free và có username cố định nên hợp nhất cho `bot_identity`; bot của project access token đổi username mỗi lần tạo token mới; merge vào nhánh được bảo vệ cần Maintainer.
- [Nguyên tắc khi GitLab Free không làm được y hệt GitHub](tickets/07-nguyen-tac-khi-thieu-tinh-nang.md): cổng merge và phê duyệt thì dừng với lỗi rõ ràng; phần còn lại làm tương đương gần nhất và ghi khác biệt.
- [Đường nối forge đặt ở đâu trong code](tickets/05-duong-noi-forge.md): một module Python `super-board-forge.py` với động từ nghiệp vụ và một adapter cho mỗi forge; schema giữ tên field kiểu GitHub; lệnh `gh` phát ra không đổi; mọi script, skill và hook của board bắt buộc đi qua.
- [Mô hình board trên GitLab: cột, chuyển cột và trạng thái Done](tickets/06-mo-hinh-board-gitlab.md): cột là label `status::*` cố định; Done là issue đã đóng có label cột; hai label thì label gắn sau cùng thắng; label `dropped` thay cho "not planned"; issue board chỉ để xem.
- [Config chọn forge và định danh project](tickets/08-config-chon-forge.md): khóa `forge`, thiếu là GitHub; khối `gitlab: {url, project}` lưu đường dẫn đầy đủ; module tự tìm config khi không được truyền; một project GitLab chỉ có một config; config cũ không bị sửa.
- [Prose của skill nói về forge thế nào](tickets/09-prose-cua-skill.md): một bản prose chỉ gọi module forge, giữ chữ "PR"; phần riêng ở `references/forge/<forge>.md`; `help --lane` là nguồn duy nhất cho prompt; allowlist theo từng động từ, `change merge` cấp riêng.
- [Cổng merge và phê duyệt trên merge request](tickets/10-cong-merge-va-phe-duyet.md): nhận cả `merge` lẫn `ff`, không tự rebase; chỉ comment `done` của người đủ quyền merge vào nhánh đích mới là phê duyệt; pipeline theo thiết lập project; exit 10 mới cho card bị GitLab từ chối; sáu hành vi an toàn phải dừng thay vì làm gần đúng.
- [Luồng onboard cho board GitLab](tickets/11-onboard-cho-gitlab.md): đoán forge ở bước 0 và vẫn 8 bước; `board setup` chạy không hỏi; `check` offline, phần cần mạng thuộc `board inspect`; khuyên dùng bot là service account cấp project, token trong file riêng ngoài repo, role thấp nhất đủ dùng, không tự gia hạn.
- [Chiến lược test cho backend GitLab](tickets/12-chien-luoc-test.md): một `glab` giả dùng chung, có trạng thái; test hợp đồng chạy trên cả hai adapter; test với GitLab thật chỉ chạy cục bộ ở `tests/live/`; mỗi nơi gọi `gh` được ghim lệnh trước rồi mới chuyển; chỉ `review-remembers` có eval bản GitLab.
- [Cơ chế bảo vệ quota trên GitLab](tickets/13-bao-ve-quota-tren-gitlab.md): chỉ phản ứng với `429`: chờ theo `Retry-After` rồi gửi lại một lần, cả đọc lẫn ghi; vẫn bị chặn hoặc phải chờ trên 90 giây thì dừng (exit 79), người dùng tự resume; thêm động từ `run guard` và `run quota`; không tự giảm `max_workers`.
- [Khóa nhận việc khi GitLab chỉ có một assignee](tickets/14-khoa-nhan-viec-mot-assignee.md): assignee gán bằng `APPEND` rồi đọc lại, chỉ thắng khi đúng bằng `[mình]`, thua là exit 11; chỉ bot mới claim; card đã có assignee thì board không đụng tới; một board chỉ chạy ở một nơi tại một thời điểm.
- [Đẩy nhánh lên GitLab tự host bằng token hoạt động thế nào](tickets/15-day-nhanh-len-gitlab-bang-token.md): token scope `api` là đủ; credential helper đọc file token đặt được trong phạm vi repo, worktree thừa hưởng; helper của `glab` thiếu `GITLAB_TOKEN` thì lặng lẽ đẩy bằng login của người dùng; dùng lại token cũ để gia hạn làm chết token mới.
- [super-collect trên GitLab: khai thác lịch sử và khử trùng card](tickets/16-super-collect-tren-gitlab.md): thêm động từ `change history`; khử trùng bằng cách đọc toàn bộ issue, không dùng `search`; card `dropped` không bị tạo lại; verifier lọc 500 merge request gần nhất tại chỗ; nguồn issue ngoài board tên `gitlab`; không có eval riêng.
- [Board đẩy nhánh bằng danh tính bot thế nào](tickets/17-board-push-bang-bot.md): động từ `change push` và `change prune` truyền token bot theo từng lệnh, không ghi cấu hình; thiếu token thì dừng, không lùi về người dùng; tác giả commit và `git-sync` vẫn là người dùng; không cấp `git push` cho agent trên board GitLab.
- [Đăng ảnh chụp vào merge request thế nào](tickets/18-anh-chup-tren-merge-request.md): ảnh đã commit với URL raw theo SHA, không upload; động từ `repo raw-url` dựng URL offline và kiểm file có trong commit; Guest trên project private không thấy ảnh, ghi thành khác biệt.
- [Hook bảo vệ và git-sync trên GitLab](tickets/19-hook-bao-ve-va-git-sync.md): chặn ghi mọi loại token GitLab và chặn đọc file token của bot; hook push opt-in chặn thêm push option tự merge; `git-sync` tìm nhánh mặc định bằng `git ls-remote --symref`, không gọi API của forge, và coi `base_branch` của board là nhánh được bảo vệ.
- [Thử GitLab qua HTTPS với CA nội bộ và dưới đường dẫn con](tickets/20-https-ca-noi-bo-va-duong-dan-con.md): cả hai đều chạy với `glab` và `git`, khai theo từng lần gọi; push thật bằng tổ hợp `git -c` ra đúng bot; đường dẫn con chỉ thử qua proxy mô phỏng; `glab mr create` hỏng khi `origin` là SSH khác cổng nên tạo merge request qua `glab api` hoặc chạy ngoài repo.
- [Cài đặt và tài liệu nói về GitLab thế nào](tickets/21-cai-dat-va-tai-lieu.md): file CA đọc từ `http.<url>.sslCAInfo` của git; `gitlab.url` nhận HTTPS, HTTP (cảnh báo) và đường dẫn con; `get.sh` chấp nhận `gh` hoặc `glab`; trang mới `docs/forges.md`; khác biệt và giới hạn chỉ liệt kê ở `references/forge/gitlab.md`.
- [Hình thức của spec và thứ tự triển khai](tickets/22-hinh-thuc-spec-va-thu-tu-trien-khai.md): ba file tiếng Anh ở `docs/gitlab-forge/`; thêm ADR 0002 và 0003; 14 PR trong ba chặng (việc độc lập, chuyển GitHub sang module, GitLab); board GitLab bị khóa tới PR cuối; A1 và A2 gửi upstream ngay, chặng B hỏi maintainer trước; mục chưa thử chia ba nhóm.
- [Viết spec triển khai](tickets/23-viet-spec.md): spec đã duyệt ở `docs/gitlab-forge/` (`contract.md`, `gitlab.md`, `plan.md`); mười chỗ trống phát hiện khi viết đều đã chốt, gồm việc orchestrator chuyển card sang Done khi người merge vào nhánh không mặc định.

## Not yet specified

Không còn. Mọi mục đã thành ticket.

## Out of scope

- **Board cấp group trên GitLab** (một board gom nhiều project): dev chốt board ở cấp project.
- **GitLab.com và các tier trả phí:** đích đến chỉ là self-managed tier Free. Tính năng Premium không được dùng làm đường chính.
- **Forge khác (Bitbucket, Gitea):** không thuộc nỗ lực này.
- **Chuyển CI, Pages và release của chính bộ kit sang GitLab.**
