# qk

[![skills.sh](https://skills.sh/b/dakiquang/qk)](https://skills.sh/dakiquang/qk)

**Bộ agent skill cho Claude Code, Codex và omp giữ quyền quyết định ở bạn: lập plan, triển khai, kiểm chứng và review code do AI viết, với bằng chứng kiểm được.**

[English](README.md) · [Tài liệu](docs/vi/README.md) · [Changelog](CHANGELOG.md)

Bộ agent skill cho Claude Code, Codex và omp, thêm một nhóm nhỏ cách làm việc có kỷ luật lên runtime bạn đang dùng: so sánh hướng đi, lập plan, triển khai có kiểm chứng, debug, kiểm thử, bàn giao giữa các phiên, phối hợp với model thứ hai, commit và soạn nháp release notes.

qk mở rộng runtime, không thay thế nó. Mỗi skill chỉ chạy khi bạn gọi đích danh, theo thiết lập đã kiểm trên Claude Code, Codex và omp. Yêu cầu thường, plan mode, subagent, cấu hình model, quyền và luật repo vẫn do runtime giữ.

> **Trạng thái.** Dự án cá nhân, không liên quan tới công ty nào, công bố nguyên trạng. Tác giả duy trì cho công việc của chính mình và đánh phiên bản bằng tag, nhưng không cam kết hỗ trợ. Issue và pull request đều được đón nhận; không hứa sẽ phản hồi.

## Bắt đầu nhanh

Cài cho các runtime bạn dùng bằng một lệnh (cần Node.js):

```bash
npx skills add dakiquang/qk -g -a claude-code codex qwen-code -y
```

[Bắt đầu](docs/vi/getting-started.md) có cách cố định bản phát hành, cập nhật, gỡ, và cách cài thủ công không cần Node.js. Sau đó mở phiên mới và gọi một skill:

| Runtime | Ví dụ |
|---|---|
| Claude Code | `/qk-brainstorm Should the app read its configuration from environment variables or a TOML file?` |
| Codex | `$qk-brainstorm …` |
| omp | `/skill:qk-brainstorm …` (đã kiểm ở chế độ RPC; chế độ tương tác chưa kiểm) |

Tài liệu ghi tên skill dạng `qk/brainstorm`; đó là tên quy trình, không phải lệnh để gõ. Mức hỗ trợ khác nhau theo runtime và Qwen Code chưa được kiểm; xem [Runtime](docs/vi/runtimes.md).

## Vì sao có qk

> **Đủ hiểu để quyết.** Code chạy giờ đã dễ; thứ còn khó là người dùng thấy rõ để quyết định. qk chỉ tối ưu cho việc đó.

Phần lớn bộ kit giúp AI tự làm được nhiều hơn. qk trả lại cho bạn những gì cần để quyết, qua ba nguyên tắc:

- **Tách ba vai: làm, kiểm, quyết.** Bên làm không là bên kiểm cuối cùng của việc mình làm, và quyền commit, merge hay phát hành thuộc về bạn.
- **Bằng chứng, không lời khẳng định.** Báo cáo tách điều đã thấy khỏi điều mới chỉ nghe nói, và nói rõ phần chưa kiểm. Mọi báo cáo kết thúc bằng Đã làm, Bằng chứng, Chưa kiểm chứng, Cần bạn quyết định.
- **Vừa đủ.** Chỉ kiểm điều có thể làm đổi quyết định, mỗi điều một lần; không có pipeline bắt buộc; mười hai skill, khoảng 50 KB, không nạp gì cho tới khi bạn gọi skill.

Đọc [triết lý](docs/vi/philosophy.md) để biết mỗi nguyên tắc nghĩa là gì và không có nghĩa là gì. [So sánh các kit](docs/vi/evidence.md#so-sánh-các-kit) chạy cùng bộ bài đo với không kit, Superpowers và qk.

## Cách hoạt động

Skill chạy trong runtime bạn đang dùng, và chỉ khi bạn gọi hoặc khi một runner do bạn khởi động trỏ lượt agent tới nó. `qk-run` (tự bật) và dự án đồng hành `qk-harness` chạy lượt agent qua chính các runtime đó, mở pull request nhưng không bao giờ merge, và để lại bằng chứng để `qk brief` biến thành quyết định của bạn.

```mermaid
flowchart TB
    you(["Bạn"])
    you -- "gọi skill theo tên" --> runtime
    you -- "tự bật: một task" --> runner["qk-run"]
    you -- "tự bật: nhiều task" --> harness["qk-harness<br/>dự án đồng hành"]
    subgraph runtime ["Claude Code, Codex, omp"]
        skills["skill qk<br/>chỉ nạp khi bạn hoặc runner gọi"]
    end
    runner -- "lượt agent" --> runtime
    harness -- "qk agent run" --> runtime
    runner -- "run đã dừng" --> ledger[("Sổ bằng chứng")]
    harness -- "qk log run" --> ledger
    runner -- "PR sẵn sàng review" --> pr["Pull request"]
    harness -- "mỗi job một PR" --> pr
    ledger --> brief["qk sync, qk brief"]
    brief --> decide{{"Bạn quyết<br/>merge, leave, abort later"}}
    pr --> decide
```

## Skill

| Skill | Kết quả |
|---|---|
| [qk/brainstorm](docs/vi/skills/qk-brainstorm.md) | Hai đến bốn hướng đi, đánh đổi của từng hướng và một khuyến nghị |
| [qk/research](docs/vi/skills/qk-research.md) | Câu hỏi quyết định được trả lời từ nguồn chính và thí nghiệm có đối chứng |
| [qk/plan](docs/vi/skills/qk-plan.md) | Plan được tạo, audit hoặc sửa, với tiêu chí xong kiểm được |
| [qk/cook](docs/vi/skills/qk-cook.md) | Yêu cầu rõ hoặc plan đã duyệt được triển khai, kiểm chứng và tự review |
| [qk/debug](docs/vi/skills/qk-debug.md) | Cách tái hiện, nguyên nhân gốc đã kiểm và cách sửa nhỏ nhất được đề xuất |
| [qk/test](docs/vi/skills/qk-test.md) | Kiểm độc lập, phân loại lỗi và chỉ ra chỗ chưa kiểm |
| [qk/handoff](docs/vi/skills/qk-handoff.md) | Lưu ngữ cảnh phiên, hoặc nhận lại kèm kiểm độ lệch |
| [qk/morning](docs/vi/skills/qk-morning.md) | Đọc brief buổi sáng trong chat và ghi quyết định |
| [qk/agent-coord](docs/vi/skills/qk-agent-coord.md) | Một việc có giới hạn chạy trên đúng agent và model bạn nêu, kết quả được kiểm |
| [qk/commit](docs/vi/skills/qk-commit.md) | Commit đúng phạm vi; chỉ push và mở PR khi được yêu cầu, sau bước kiểm account |
| [qk/release-notes](docs/vi/skills/qk-release-notes.md) | Nháp release notes và changelog truy được nguồn, không bao giờ tự đăng |
| [qk/dogfood](docs/vi/skills/qk-dogfood.md) | Đề xuất cải thiện instruction dựa trên bằng chứng, không bao giờ tự áp dụng |
| [qk/prefs](docs/vi/skills/qk-prefs.md) | Duyệt từng đề xuất sở thích đã ghi; chỉ ghi những mục được duyệt |

Các công cụ tuỳ chọn đi kèm:

- **[qk-run](docs/vi/runner.md)** đưa một việc từ yêu cầu tới pull request ready-for-review: một cổng duyệt plan, chạy lệnh kiểm của chính plan, review bởi một họ model khác, và không bao giờ merge.
- **[Chạy qua đêm](docs/vi/overnight.md)** xếp hàng plan đã duyệt buổi tối, chạy lần lượt qua đêm và xem kết quả bằng `qk brief` buổi sáng.
- **[Trạng thái trong runtime](docs/vi/runtime-status.md)** hiện trạng thái run trong omp, Claude Code và Codex, nhắc lúc mở phiên khi có thẻ chờ quyết, và cho quyết ngay trong chat bằng `qk-morning`.
- **[Hook ghi nhận sở thích](docs/vi/preference-hook.md)** biến câu "từ nay…" thành đề xuất để bạn duyệt bằng `qk/prefs`.
- **[Sổ bằng chứng và CLI `qk`](docs/vi/ledger.md)** gom bằng chứng run/eval và kết luận model trên máy, sync trạng thái PR và in hồ sơ quyết định; chạy trong terminal thì hỏi quyết định cho từng run và có thể merge PR khi head vẫn khớp với run.
- **[Lesson](docs/vi/lessons.md)** ghi lỗi AI lặp lại thành quy tắc một dòng; chỉ bật được khi lần đo cho thấy có ích, và chỉ nạp khi có `--lessons`.

Review và chấm điểm pull request nằm ở dự án đồng hành [pr-orchestrator](https://github.com/dakiquang/pr-orchestrator).

Việc chia được thành nhiều task làm song song thì chạy bằng dự án đồng hành [qk-harness](https://github.com/dakiquang/qk-harness): mặc định có hợp đồng được review trước khi build và hai worker trên hai worktree riêng, sau đó một pull request sau khi tích hợp, và không bao giờ merge. Nó chỉ dùng qk qua [CLI contract](docs/vi/cli-contract.md). Việc một task thì `qk-run` vẫn rẻ và nhanh hơn.

## Tài liệu

- [Bắt đầu](docs/vi/getting-started.md): cài, gọi, cập nhật, cố định bản phát hành, gỡ.
- [Quy trình](docs/vi/workflows.md): dùng skill nào cho ý tưởng mơ hồ, thay đổi đã rõ, lỗi, chuyển phiên hoặc phát hành.
- [Case study](docs/vi/case-study-csv-export.md): một tính năng từ ý tưởng tới pull request đã merge.
- [Runtime](docs/vi/runtimes.md) và [Bằng chứng kiểm thử](docs/vi/evidence.md): mỗi runtime hỗ trợ gì và thực tế đã kiểm những gì.
- [Mục lục đầy đủ](docs/vi/README.md).

Instruction của skill viết bằng tiếng Anh. Tài liệu cho người đọc có cả tiếng Anh và tiếng Việt. Báo cáo theo ngôn ngữ bạn dùng.

## Kiểm tra

```bash
python3 scripts/validate.py
python3 -m unittest discover -s tests
```

Validator kiểm metadata của skill, thiết lập gọi đích danh, link nội bộ, cặp trang tiếng Anh và tiếng Việt, đường dẫn cá nhân và chuỗi giống secret; kiểm tĩnh không chứng minh runtime cô lập skill; các giới hạn khác nằm ở [Bắt đầu](docs/vi/getting-started.md#6-kiểm-bộ-kit). CI chạy cả hai lệnh và quét gitleaks.

## Giấy phép

[MIT](LICENSE). Tác giả: [Quang Dang](https://quangdk.com).
