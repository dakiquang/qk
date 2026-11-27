# Chạy qua đêm

[English](../en/overnight.md) · [Mục lục](README.md) · [Runner](runner.md) · [Sổ bằng chứng](ledger.md)

Duyệt plan vào buổi tối, để [runner](runner.md) chạy lần lượt từng run qua đêm, và quyết định kết quả vào buổi sáng. Bạn cần `qk` trên `PATH` (xem [Cài từ bản clone](ledger.md#cài-từ-bản-clone)), checkout chính không còn thay đổi chưa commit, và macOS cho `caffeinate` và `--notify`. Thông báo của runner in cùng lệnh con dưới dạng `qk-run …`; `qk run …` là cùng một lệnh.

```mermaid
flowchart TB
    subgraph evening ["Buổi tối"]
        direction LR
        start["qk run start"] --> read["Đọc, sửa plan.md"] --> queue["qk run approve --later"]
    end
    subgraph night ["Ban đêm"]
        direction LR
        drain["qk run drain --until 07:00"] --> runs["Chạy lần lượt từng run<br/>chờ hết giới hạn hạn mức"] --> ledger[("Sổ bằng chứng")]
    end
    subgraph morning ["Buổi sáng"]
        direction LR
        sync["qk sync"] --> brief["qk brief<br/>mỗi run một thẻ"] --> decide{{"merge, leave,<br/>abort later, resume later"}}
    end
    evening --> night --> morning
```

## Buổi tối

1. Khởi động từng việc. `start` in id của run dưới dạng `qk-run <id>`, rồi lập plan và dừng với `Plan ready: …`:
   ```bash
   qk run start "Thêm X. Xong khi <lệnh kiểm> pass." --repo <path>
   ```
2. Đọc `plan.md` trong thư mục run: mặc định `~/.local/state/qk-run/<id>/plan.md`, hoặc dưới `$QK_RUN_STATE_DIR`, hay `$XDG_STATE_HOME/qk-run`, khi có đặt. Sửa thẳng file, hoặc lập lại plan bằng `qk run revise <id> "<góp ý>"`.
3. Xếp hàng:
   ```bash
   qk run approve <id> --later
   ```
   `approve` đọc lại `plan.md`, từ chối plan không có khối `qk-verify`, đóng băng thành `approved-plan.md`, in các lệnh kiểm sẽ chạy và chuyển sang bước `queued`.
4. Lặp lại cho các việc khác. Run trong hàng đợi chạy theo thứ tự cũ nhất trước.

## Ban đêm

```bash
caffeinate -i qk run drain --until 07:00 --notify
```

Một đêm mà hạn mức Claude chặn hai run, drain chờ tới giờ mở lại và mọi run đều xong, sẽ kết thúc như sau (các dòng tiến độ của từng run nằm phía trên):

```text
claude limited; 2 runs waiting until 23:52.
Drain: 4 done, 0 blocked, 0 left queued.
```

- Mỗi lần một run, run xếp hàng sớm nhất trước. `drain` thứ hai thoát với `another drain is already running`.
- `--until 07:00` nghĩa là 07:00 kế tiếp sau thời điểm hiện tại. Hạn chỉ được kiểm trước khi bắt đầu một run: run đang chạy vẫn chạy xong, rồi drain in `Deadline reached; N queued runs left.` Run chưa bắt đầu vẫn nằm trong hàng đợi cho lần drain sau.
- `--notify` hiện một thông báo cho mỗi run bị chặn và một thông báo tổng kết. Thông báo lỗi chỉ in cảnh báo.
- Giới hạn hạn mức: khi một lượt agent dừng vì runtime chạm giới hạn (giới hạn 5 giờ hoặc giới hạn phiên của Claude, giới hạn sử dụng của Codex), run bị chặn và trạng thái ghi `limited` (runtime và giờ mở lại). Khi có `--until`, drain chờ: khi hàng đợi đã hết, nó ngủ tới 2 phút sau giờ mở lại mà thông báo ghi, báo điều đó (`claude limited; 2 runs waiting until 23:52.`), chạy tiếp các run đó rồi làm tiếp. Thông báo không ghi giờ mở lại thì thử lại mỗi 30 phút; mỗi run được thử lại tối đa 3 lần trong một drain. Giờ mở lại sau hạn thì drain dừng với `Gave up: claude limit resets after the 07:00 deadline; …`, và các run vẫn bị chặn chờ `qk run resume`. Chỉ run đi qua hàng đợi mới được chạy tiếp; run bị chặn vì lý do khác thì để cho bạn. `--wait-limits` bật việc này khi không có `--until`, `--no-wait-limits` tắt nó.
- Dòng cuối là `Drain: X done, Y blocked, Z left queued.`, thêm `(N by a usage limit)` sau số bị chặn khi có run đang chờ hạn mức. Mã thoát là 1 nếu có run bị chặn.
- Nhật ký phiên: mỗi drain giữ được `drain.lock` tự ghi nhật ký phiên của nó, `drain-YYYYMMDD-HHMMSS.log` (thêm `-2`, `-3`, … khi một drain bắt đầu cùng giây với drain trước), trong thư mục state cạnh các thư mục run, và in `Drain log: <path>` lúc bắt đầu, nên không cần `| tee`. Mỗi dòng mở đầu bằng mốc giờ `[YYYY-MM-DD HH:MM:SS]`. Nhật ký ghi lúc bắt đầu (`--until` và hạn, `--wait-limits`, `--notify`, id các run trong hàng đợi), lúc mỗi run bắt đầu kèm đường dẫn `run.log` của nó và bước mà run dừng lại, lý do bị chặn, các lần chờ hạn mức, lúc tới hạn, và lúc drain kết thúc kèm nguyên nhân (`deadline`, `queue empty`, `limit resets after the deadline`, hoặc `error` sau Ctrl-C hay một lỗi bất ngờ). Nhật ký không chứa output của agent (cái đó nằm trong `run.log` của từng run), không có biến môi trường, token hay prompt. Drain bị `drain.lock` từ chối thì không ghi gì. Drain không mở được nhật ký thì dừng trước mọi lượt agent. Drain bị kill có thể không có dòng kết thúc; dòng `run … start` cuối cùng không có dòng kết thúc tương ứng cho biết run mà drain đang làm.

## Buổi sáng

```bash
qk sync
qk brief
```

Hoặc đọc cùng các thẻ đó trong omp, Claude Code hay Codex bằng skill [qk-morning](skills/qk-morning.md); [adapter runtime](runtime-status.md) nhắc bạn lúc mở phiên khi có thẻ chờ.

`qk sync` đọc trạng thái PR bằng `gh` và in `Decision snapshots: N recorded; N unchanged; N failures.` (thoát 1 khi có lỗi). `qk brief` in một thẻ cho mỗi run. Thẻ của run không bị chặn hiện:

- dòng tiêu đề kết thúc bằng `RISK: <level> — <rule>; full: qk show --id <id>` (quy tắc dài quá 100 ký tự bị cắt);
- `Done`, `Evidence`, `Unchecked`, `History`;
- `Decision: human decision required; …`.

Thẻ của run bị chặn chỉ hiện dòng tiêu đề, rồi `Done`, `Next` và `History`. Thẻ của run dừng giữa chừng cũng vậy (xem [Khi có sự cố](#khi-có-sự-cố)).

Thẻ xếp theo high, medium, low; trong cùng mức, run dừng giữa chừng đứng trước, rồi tới run bị chặn. Quy tắc khớp đầu tiên quyết định mức, và nội dung quy tắc được in ra:

- **high:** `stopped at <stage> (runner gone)`, `blocked at <stage>: <reason>`, `<n> blocker/important findings remain` (finding nit không tính; run ghi trước khi sổ lưu mức độ hiện `<n> findings remain (severity unknown)` và tính mọi finding còn lại), `verify failed (<n> nonzero)`, `sensitive file <path>` (`+N more`). Nhạy cảm nghĩa là `.github/`, manifest và lockfile phụ thuộc (`package.json`, `*.lock`, `pyproject.toml`, `go.mod`, `Cargo.toml`, `Gemfile`, `Dockerfile`, `requirements*.txt`, …), `*.tf`, `migrations/`, hoặc đường dẫn chứa `auth`, `secret`, `permission` hay `policy`.
- **medium:** `fix round used`, `<n> lines changed` (trên 300), `<n> files changed` (trên 10), `PR head differs from recorded commit`, `never synced`, `scope unknown`.
- **low:** `no rule matched`.

Các quy tắc không trao quyền duyệt. Brief bỏ qua run đã abort, run không bị chặn có PR đã merge hoặc đóng, và run chưa có PR trừ khi run bị chặn hoặc dừng giữa chừng. Khi không có gì để hiện, brief in `No open, unknown or blocked runs recorded.`

Thẻ của run bị chặn hiện `Next: qk run resume <id> after fixing the cause, or qk run abort <id>`; run dừng vì giới hạn hạn mức hiện `RISK: medium — waiting for claude limit until 23:50` và `after the limit resets`. Xem nguyên nhân bằng `qk run status <id>`. `resume` chạy trong terminal của bạn, không trong drain. Nếu run bị chặn ở verifying, reviewing hoặc fixing, phần bạn tự sửa được kiểm và review lại (xem [Quyền](runner.md#quyền)). `qk run abort <id>` giữ lại worktree; xoá nó bằng `git worktree remove`.

### Quyết định ngay trong terminal

Khi cả stdin lẫn stdout là terminal, `qk brief` hỏi sau mỗi thẻ. Khi output được pipe hoặc chuyển hướng, nó chỉ in và không gọi mạng.

- Run không bị chặn: `[y] merge  [n] leave  [d] diff  [s] skip`. `y` merge bằng `gh`, và chỉ khi head của PR vẫn đúng commit mà run đã ghi: nó kiểm tài khoản `gh` đang active có quyền merge ở repo đó không (không có thì báo ngay, trước khi hỏi gì; thoát rồi chạy lại bằng `GH_TOKEN="$(gh auth token --user <account>)" qk brief`), đọc các cách merge repo cho phép, hỏi chọn cách nào khi có nhiều cách (`merge` nghĩa là tạo merge commit; Enter giữ cách đầu tiên, là squash khi repo cho phép), và truyền `--match-head-commit`. Khi repo có merge queue hay auto-merge, GitHub có thể nhận lệnh merge trước khi PR thật sự được merge: brief báo rõ và ghi `merged=false`, rồi lần `qk sync` sau sẽ ghi trạng thái cuối. Nếu không merge được, nó in `qk brief: not merged: <reason>` rồi hỏi lại. `d` in diff của PR rồi hỏi lại. `n` ghi lại rằng bạn để nguyên PR.
- Run bị chặn: `[a] abort later  [r] resume later  [s] skip`. Hai lựa chọn này chỉ ghi lại ý định; bạn tự chạy `qk run abort` hoặc `qk run resume`.
- Run dừng giữa chừng: `[a] abort later  [s] skip`. `a` chỉ ghi lại ý định.
- `s` không ghi gì. Hết input (Ctrl-D) thì dừng hỏi; các thẻ còn lại chỉ được in.

Mỗi lựa chọn được ghi vào sổ thành một decision với `source=user`, rồi in `Recorded <choice>: <id>`. Lựa chọn đã ghi không ẩn thẻ; PR đã merge rời khỏi brief sau lần `qk sync` kế tiếp.

Khi không có terminal, ví dụ khi một agent trong khung chat chạy lệnh thay bạn, ghi từng quyết định bằng `qk decide <run-id> merge|leave|abort-later|resume-later`. Lệnh chỉ nhận đúng các lựa chọn mà thẻ đó có, áp cùng các bước kiểm trước khi merge (head đúng commit đã ghi, quyền merge, `--match-head-commit`), và cần `--method` khi repo cho phép nhiều cách merge. Chỉ chạy lệnh này theo đúng lựa chọn người dùng đã nói, kể cả cách merge; agent không được tự chọn. Quyết định được ghi y như trong brief, nhưng với `via=decide` thay vì `via=brief`, và `elapsed_s` để trống vì không có thẻ nào được bấm giờ. `source=user` gán lựa chọn cho người dùng; nó không chứng minh ai đã gõ lệnh. Các agent do `qk-run` khởi động được dặn không bao giờ merge hay chạy `qk decide`.

## Khi có sự cố

- **Drain bị dừng giữa chừng** (Ctrl-C, đóng terminal, bị kill) để run đó kẹt ở bước đang chạy. `resume`, `approve` và `drain` đều bỏ qua nó. Khi run đang làm việc, runner giữ `run.lock` trong thư mục run và hệ điều hành nhả khoá khi tiến trình chết, nên `qk brief` hiện run đang ở bước làm việc mà khoá trống là `stopped at <stage> (runner gone)`, kèm `Next: qk run status <id>, then qk run abort <id>`. Khoá trống chỉ cho biết runner đã chết: agent mà runner khởi động chạy trong session riêng và có thể vẫn đang làm nốt lượt trong worktree, nên làm theo [Khôi phục run dừng giữa chừng](#khôi-phục-run-dừng-giữa-chừng) trước khi abort. Chỉ `qk run abort <id>` đưa run ra. Abort để nguyên nhánh, nhánh đã push và PR nếu có.
- **Giới hạn hạn mức** được chờ như mô tả ở [Ban đêm](#ban-đêm). **Lỗi đăng nhập**, và giới hạn khi không có `--until`, làm run đó dừng ở `blocked`, và drain chuyển sang run kế tiếp, run này có thể bị chặn vì cùng lý do.
- **Hai việc cùng lúc:** drain không bao giờ chạy hai run trong hàng đợi cùng lúc, nhưng không chặn `start`, `approve` không có `--later`, hay `resume` mà bạn tự chạy ở terminal khác.
- **Máy ngủ:** máy ngủ thì agent và drain tạm dừng. Giữ `caffeinate -i` trước `drain`.

### Khôi phục run dừng giữa chừng

1. Xác minh runner **và mọi writer nó khởi chạy** đã dừng trước khi abort hay commit. `qk run abort` không dừng các tiến trình đó.
   - `qk brief` hiện `stopped at <stage> (runner gone)` chỉ có nghĩa là `run.lock` đã trống.
   - Dùng `pgrep -fl -- "<id>"` và `lsof +D <worktree>` để tìm agent hoặc lệnh còn dùng worktree. **Kết quả trống không chứng minh đã hết writer:** tiến trình con có thể đổi thư mục, đóng file, rồi ghi vào worktree sau.
   - Xác định PID/process group của agent và các lệnh con từ nhật ký runtime của run cùng `ps -axo pid,ppid,pgid,command`. Theo dõi những tiến trình đã xác định kể cả khi tiến trình cha đã chết; lệnh con có thể không mang id của run.
   - Chờ writer đã xác định chạy xong, hoặc chỉ dừng tiến trình bạn sở hữu hay được phép dừng; xác nhận chúng đã thoát. Không dùng `pkill` khớp rộng.

   Nếu không xác định được agent và các writer con, giữ nguyên worktree và nhờ người vận hành phiên gốc xác định chúng. Không abort, commit hay khởi động writer mới chỉ vì các lệnh tìm kiếm không in gì.
2. Khi các writer đã dừng, chạy `qk run abort <id>`. Lệnh giữ lại nhánh và worktree, và in đường dẫn worktree.
3. Xem cả phần staged, unstaged và untracked: `git -C <worktree> status --untracked-files=all`, `git -C <worktree> diff --cached` và `git -C <worktree> diff`. Chỉ commit các thay đổi đã review trên một nhánh local mà bạn chấp nhận, ví dụ nhánh `qk/…` của run. Chưa push.
4. Trước mọi lần push, kiểm lại: chạy các lệnh trong khối `qk-verify` của `approved-plan.md` từ gốc worktree, và cho người review thay đổi. Chỉ tự push hoặc mở PR sau bước đó.

## Tài khoản publish

Tài khoản `gh` đang hoạt động phải có quyền push vào repo. Runner kiểm ở `start`, kiểm lại ngay trước bước implementing (dù `approve` hay `drain` khởi động nó, và khi `resume` chạy lại nó), và ngay trước khi push; `gh pr create` cũng dùng tài khoản đó. `git push` dùng thông tin đăng nhập riêng của git, nên chúng cũng phải push được; với origin SSH, key quyết định, và bước kiểm không biết key thuộc tài khoản nào. Từ bản clone qk, kiểm mà không đổi gì:

```bash
python3 skills/qk-commit/scripts/qk_preflight.py identity --repo <path>
```

Kiểm thất bại trước bước implementing thì run bị chặn ở `implementing` kèm báo cáo của bước kiểm, và không agent nào được gọi. Đổi tài khoản (Cách 1 hoặc Cách 2 bên dưới), rồi `qk run resume <id>`. Drain chuyển sang run kế tiếp, run này cũng bị chặn y như vậy cho tới khi tài khoản được sửa.

**Cách 1: đổi tài khoản đang hoạt động.** Chạy `gh auth switch -u <other-account>` trước `start`, giữ nguyên suốt lúc drain, rồi `gh auth switch -u <your-account>` sau đó. Cách này chỉ áp dụng cho `git push` khi git lấy thông tin đăng nhập github.com từ `gh auth git-credential`; kiểm bằng `git config --get-regexp '^credential'`. Việc đổi có tác dụng toàn cục, nên mọi terminal khác cũng thấy.

**Cách 2: chỉ một terminal, không đổi gì toàn cục.** `GH_TOKEN` được ưu tiên hơn đăng nhập `gh` đã lưu, còn các biến `GIT_CONFIG_*` thêm cấu hình git cho shell này và các tiến trình con. Helper rỗng xoá các credential helper khác của bạn cho github.com:

```bash
export GH_TOKEN="$(gh auth token --user <other-account>)"
export GIT_CONFIG_COUNT=2
export GIT_CONFIG_KEY_0=credential.https://github.com.helper GIT_CONFIG_VALUE_0=
export GIT_CONFIG_KEY_1=credential.https://github.com.helper GIT_CONFIG_VALUE_1='!gh auth git-credential'
```

Chạy `start`, `drain` và `qk sync` trong terminal đó. Agent khởi động từ đó thừa hưởng các biến này, và agent triển khai chạy ở chế độ ghi.
