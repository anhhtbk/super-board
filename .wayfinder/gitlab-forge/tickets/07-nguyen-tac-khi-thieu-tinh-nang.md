---
title: Nguyên tắc khi GitLab Free không làm được y hệt GitHub
label: wayfinder:grilling
status: closed
assignee: anhhtbk 
blocked_by: []
---

## Question

Khi một hành vi không tái hiện được y hệt trên GitLab tier Free, super-board làm gần đúng hay dừng?

Đề xuất khi vẽ map, dev chưa xác nhận: tùy mức an toàn. Phần liên quan cổng merge và phê duyệt thì dừng với lỗi rõ ràng; phần còn lại làm tương đương gần nhất và ghi khác biệt vào tài liệu.

Cần chốt: nguyên tắc chung, danh sách những hành vi được coi là thuộc nhóm an toàn, và cách thông báo cho người dùng khi một tính năng chạy ở chế độ gần đúng.

## Resolution

Dev chốt trong phiên vẽ map: **tùy mức an toàn**.

- Hành vi thuộc cổng merge và phê duyệt: nếu GitLab tier Free không tái hiện được đúng ngữ nghĩa, super-board **dừng với lỗi rõ ràng**, không chạy gần đúng.
- Mọi hành vi còn lại: dùng cách tương đương gần nhất và ghi khác biệt vào tài liệu.

Hai phần còn mở được chuyển sang [Cổng merge và phê duyệt trên merge request](10-cong-merge-va-phe-duyet.md): danh sách cụ thể những hành vi thuộc nhóm an toàn, và cách báo cho người dùng khi một tính năng chạy ở chế độ gần đúng.
