---
title: Chiến lược test cho backend GitLab
label: wayfinder:grilling
status: closed
assignee: anhhtbk
blocked_by: [05-duong-noi-forge.md]
---

## Question

Đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md): test quét mở rộng sang `skills/**`, `workflows/` và prompt trong script; grader `loaded-prior` đọc log của `gh` giả.

Đã chốt ở [Đường nối forge đặt ở đâu trong code](05-duong-noi-forge.md): test `gh` giả hiện có phải xanh mà không sửa kỳ vọng (đây là tiêu chí cho đường GitHub), và có một test quét code cấm gọi `gh` hoặc `glab` ngoài adapter.

Test hiện giả lập GitHub bằng `gh` giả trên PATH, fixture JSON và `evals/_stubs/bin/gh`; `tests/run-safety.sh` chạy offline hoàn toàn và CI chạy trên Linux, macOS, Windows.

Cần chốt:

- Backend GitLab test bằng `glab` giả theo cùng kiểu, hay test ở mức giao diện trung lập với một backend giả chung.
- Có bộ test hợp đồng chạy cùng một kịch bản trên cả hai backend không.
- Có test tích hợp với instance thật không, chạy ở đâu (chỉ cục bộ, hay CI có dịch vụ GitLab), và nó có nằm ngoài `run-safety.sh` không.
- Eval nào cần bản GitLab.
- Tiêu chí để nói đường GitHub không bị ảnh hưởng.

## Resolution

Dev chốt trong một vòng thảo luận, đồng ý toàn bộ đề xuất.

**Tầng giả lập.** Test đường GitLab bằng `glab` giả trên PATH, kể cả test của các script gọi module forge. Không có backend giả ở mức động từ: nó bỏ qua adapter, nơi có nhiều bẫy nhất.

**`glab` giả.** Một bản dùng chung, viết bằng Python, giữ trạng thái issue, label, note và merge request trong file JSON, vì adapter ghi rồi đọc lại để xác nhận.

- Payload mẫu lấy từ instance thật, đã bỏ token và dữ liệu cá nhân.
- Lệnh lạ thì báo lỗi, không trả "ok".
- Test bật được từng lỗi: `429`, `401`, mất kết nối sau khi ghi, agent khác chen vào.

**Bộ test hợp đồng.** Cùng một kịch bản chạy trên cả hai adapter, chỉ cho phần chung: tên và kiểu field, `null` khi không có dữ liệu, exit code 3/64/66/69/79, file dừng, `--best-effort`. Hành vi riêng (label cột, exit 10) nằm trong bộ test của từng adapter.

**Test với GitLab thật.** Chỉ chạy cục bộ, khi được gọi rõ ràng; không vào CI, không chặn phát hành.

- Đặt ở `tests/live/`, nên `run-safety.sh` không tự nhặt vào.
- Chạy lại kịch bản hợp đồng cùng các ca riêng của GitLab, nên cũng phát hiện `glab` giả đã lệch thực tế.
- Tự tạo project tạm rồi xóa đúng project đó. Mặc định chỉ nhận địa chỉ loopback.
- Ca về quyền dùng tài khoản không phải admin, vì `root` che lỗi thiếu quyền.
- Chạy trước khi gửi PR sửa adapter GitLab, và khi nâng phiên bản `glab` hoặc GitLab tối thiểu. PR ghi kết quả.

**Tiêu chí đường GitHub không bị ảnh hưởng.** Test hiện có xanh mà không sửa kỳ vọng là chưa đủ: `tests/test-card.sh` chẳng hạn chỉ đếm số lần gọi rồi `grep` vài tham số. Mỗi nơi gọi được chuyển theo hai commit:

1. Thêm test ghim đủ danh sách lệnh `gh` và tham số, xanh trên code cũ.
2. Chuyển sang module forge; test đó vẫn xanh, không sửa.

Test ghim ở lại lâu dài. Chỉ miễn hai thay đổi đã chốt ở [Prose của skill nói về forge thế nào](09-prose-cua-skill.md): `tests/test_run_allowlist.py` và grader `loaded-prior`.

**Eval.** Chỉ `review-remembers` có bản GitLab: kiểm agent đọc comment cũ qua module và không tự chạy `glab mr merge`. Eval của `super-collect` do [super-collect trên GitLab](16-super-collect-tren-gitlab.md) quyết định.

**Ca bắt buộc phải có test offline.**

- Sáu hành vi trong nhóm an toàn của [Cổng merge và phê duyệt trên merge request](10-cong-merge-va-phe-duyet.md): mỗi mục ít nhất một ca phải từ chối, và kiểm rằng lệnh merge không được gửi. Riêng squash và "không rõ đã merge chưa" chỉ lộ ra sau khi gửi, nên kiểm rằng super-board dừng và không gửi lại.
- Mỗi chỗ `glab` báo thành công sai: một ca.
- Mỗi dòng trong bảng đọc cột ([Mô hình board trên GitLab](06-mo-hinh-board-gitlab.md)) và bảng "Khi không merge được": một ca.

**Windows.** CI chỉ thêm bước biên dịch module forge và các adapter, vì `super-board-status.py` sẽ dùng chúng. Không chạy thêm bộ test nào trên Windows.
