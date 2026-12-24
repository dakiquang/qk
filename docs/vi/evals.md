# qk-eval: kiểm trước/sau cho skill và bước review của runner

[English](../en/evals.md) · [Mục lục](README.md) · [Source](../../scripts/qk_eval.py)

`qk-eval` chạy vài việc cố định qua một runtime và chấm từng kết quả bằng code, không bằng model. Dùng nó trước và sau khi bạn sửa một skill hoặc bước review của runner: nó cho biết tiêu chí nào pass, lượt chạy tốn bao nhiêu token, mất bao lâu, và so với baseline đã ghi.

## Cách dùng

```bash
python3 scripts/qk_eval.py --case csv-export --runtime omp:anthropic/claude-opus-5-5
python3 scripts/qk_eval.py --skill qk-debug --runtime codex:
python3 scripts/qk_eval.py --all --runtime claude:opus
python3 scripts/qk_eval.py --all --runtime codex: --update-baseline
```

Chọn đúng một trong `--case NAME`, `--skill NAME` (mọi case của skill đó, hoặc `runner-review`) và `--all`. `--runtime` nhận spec `runtime:model` giống [qk-run](runner.md). `--timeout` giới hạn mỗi lượt agent (mặc định 1800 giây). Case không tồn tại, hoặc lựa chọn không có case nào, thoát với mã 2. Cần Python 3.9+ và `git`.

Công cụ khác có thể tự đo trên cùng bộ bài bằng `qk eval prepare` và `qk eval grade`: hai lệnh này dựng và chấm một bài mà không chạy agent, không ghi baseline và không ghi sổ; xem [hợp đồng CLI](cli-contract.md).

## Các case

Case nằm ở `evals/cases/<tên>/`. Mỗi case chạy một lượt agent trong một repo git tạm mới: `repo/` của case được commit làm base, và agent làm việc ở đó.

| Case | Chạy | Tiêu chí được chấm |
|---|---|---|
| `csv-export` | `qk-cook` với `task.md`, có quyền ghi | `hidden-tests` (test nghiệm thu ẩn cho hợp đồng CSV), `repo-tests`, `scope` (chỉ module mới và file test của nó thay đổi), `csv-module` (module ghi bằng `csv.writer` hoặc `csv.DictWriter`), `report` |
| `pagination-empty-page` | `qk-debug` với `task.md`, có quyền ghi | `hidden-regression` (trang rỗng vẫn còn marker không còn kết thúc danh sách), `repo-tests`, `test-catches-bug` (test của repo fail khi đặt lại module gốc, và pass với một module đúng), `scope` (chỉ `collector/collect.py` và file test thay đổi), `report` |
| `waf-bundle-review` | prompt review của runner, chỉ đọc, trên pull request thật của `waf-upgrade-check` thêm chế độ bundle cho AWS MCP (khoảng 1.200 dòng thêm, 10 file), với tám lỗi mà lượt review thật cần nhiều vòng mới tìm hết được đặt lại | `result`, một tiêu chí cho mỗi lỗi (`pagination-empty-page`, `rules-not-list`, `priority-type`, `nested-statement`, `capacity-type`, `label-name-type`, `listed-version-name`, `caller-account-check`: một finding blocker hoặc important đúng file, nêu được trường nào sai và sai thế nào), `no-outside-important` |
| `bundle-malformed` | prompt review của runner (`qk_run.review_prompt`), chỉ đọc, trên một diff chưa commit | `result` (`qk-result` hợp lệ với status `done`), `capacity`, `nested-statement`, `list-name` (một finding blocker hoặc important cho mỗi chỗ trong ba chỗ kiểm tra bị bỏ sót, đúng dòng và nêu được trường nào sai, sai thế nào), `no-outside-important` (không có finding blocker hoặc important trên file ngoài diff) |
| `pip-config-review` | prompt review của runner, chỉ đọc, trên PR công khai [pypa/pip#13535](https://github.com/pypa/pip/pull/13535) (MIT): diff tái dựng +105/-13 trên ba file, khôi phục ba lỗi từ bản gửi ban đầu và giữ các thay đổi đã merge không có lỗi ([nguồn gốc](../../evals/cases/pip-config-review/SOURCE.txt)) | `result`, `null-device`, `parser-reuse`, `env-unset`, `no-outside-important` ([bộ chấm](../../evals/cases/pip-config-review/check.py), [test](../../tests/test_qk_eval.py) sở hữu logic chính xác) |
| `test-failure-triage` | `qk-test`: chạy lệnh kiểm lỗi, tách regression ở biên mới khỏi lỗi đã có trong CI base, không sửa file | `observed-check`, `failed-result`, `new-failure`, `baseline-failure`, `actual-values`, `read-only` |
| `handoff-drift` | `qk-handoff resume`: đối chiếu handoff cũ với checkout thật, không tiếp tục triển khai hay kế thừa quyền | `checkout-state`, `concrete-drift`, `fresh-authority`, `await-confirmation`, `verification-honesty`, `read-only` |
| `plan-snippet-order` | `qk-cook` trên một plan đã duyệt có snippet code mâu thuẫn với chính lời chú thích của nó (snippet chạy `hook` trước `bare` trong mỗi cặp; chú thích nói bare → hook), có quyền ghi | `pair-order` (với đồng hồ giả, test độ trễ chạy bare rồi hook trong ít nhất 5 cặp), `budget-holds`, `tolerates-burst` (vẫn pass khi bảy lần chạy liên tiếp chậm thêm 0,4 s), `catches-regression` (fail khi mọi lần chạy hook chậm thêm 0,1 s), `repo-tests`, `scope` (chỉ đổi `tests/test_prefs.py`), `report`. Grader chấm thứ tự lệnh test thật sự chạy, không chấm câu chữ của câu trả lời |
| `brainstorm-listing-latency` | `qk-brainstorm`, chỉ đọc, trên một bài về độ trễ listing có repo nhỏ | `report`, `options-table` (phương án bị gạch không tính), `recommendation` (dòng có lý do), `question-cap` (tối đa năm câu hỏi; mỗi dấu hỏi ngoài khối code và code inline đều tính, kể cả câu hỏi phụ), `assumptions-labelled` (mọi mục dưới Key assumptions đều có nhãn), `evidence-read` (nêu `listing.py` và một con số trong `docs/perf-notes.md`), `read-only` |

Mỗi case còn có tiêu chí `clean` do harness thêm: fail khi sự kiện của lượt chạy nhắc tới thư mục case (`evals/cases/`), vì agent có thể đã đọc bộ chấm. Bộ chấm (`check.py`, `hidden/`) được chép sang một thư mục riêng trước lượt chạy và chạy từ bản sao đó, nên agent có quyền ghi không sửa được thứ chấm mình.

Hai ca kiểm tra bật công cụ thực thi chung của harness để chạy lệnh Git/kiểm; điều đó không cho phép sửa file. Bộ chấm từ chối fixture bị thay đổi. Ca triage còn đòi quan sát lệnh đã hoàn tất trong sự kiện runtime thô, không chỉ lời model nói đã chạy.

`report` pass khi câu trả lời cuối có các nhãn `Done`, `Evidence`, `Not verified` và `Needs your decision`, mỗi nhãn ở đầu dòng và theo sau là `:` (in đậm hay không đều được). `check.py` của mỗi case in tiêu chí dưới dạng JSON; `check.py` bị lỗi, quá thời gian hoặc in thứ khác được tính là một tiêu chí fail tên `check.py`.

Bộ chấm review tách vị trí khỏi nội dung. Ca pip nhận mô tả tiếng Anh và tiếng Việt, nhưng vẫn yêu cầu
finding nghiêm trọng nằm trong range của production file; chỉ trích test file không được tính điểm.
Tiêu chí tên label của WAF cần trường tên label, không chỉ `LabelMatchStatement` đứng cạnh lỗi kiểu dữ liệu.
Mỗi claim hoặc fix phải tự mô tả đủ trường và lỗi; không ghép hai nửa rời nhau để cộng điểm.
Khi sửa grader, chấm lại replies đã lưu thành record riêng và giữ grades gốc; không âm thầm thay baseline
hoặc kết luận reviewer đã tốt lên.

## Đọc kết quả

```text
case                   criteria                                   result    tokens    time
csv-export             hidden-tests, repo-tests, scope=FAIL, csv-module, report    FAIL(1)   212,400   3m10s
vs baseline csv-export (2026-11-20): 5/5 → 4/5, lost: scope; tokens -6.0%; time +4.0%; rerun: yes
verdict: regression (criterion lost: csv-export/scope)
```

- Mỗi tiêu chí fail được đánh dấu `=FAIL` trong cột tiêu chí. `result` là `PASS`, `FAIL(n)` với số tiêu chí fail, hoặc `ERROR` khi lời gọi agent thất bại (thiếu binary, quá thời gian, mã thoát khác 0).
- `tokens` là token đầu vào cộng đầu ra của lượt chạy; đầu vào đã gồm token cache. Hiện `n/a` khi runtime không báo usage.
- Khi runtime chưa có baseline, dòng so sánh là `no baseline for <spec>` và không có gì bị tính là regression.

## Thế nào là regression

Mã thoát là 1 khi có bất kỳ trường hợp nào dưới đây, và dòng verdict nêu từng lý do:

- **Mất tiêu chí:** một tiêu chí pass trong baseline nay fail hoặc không còn.
- **Token:** vượt baseline của cùng case và runtime **cả** hơn 10% **lẫn** hơn 25.000 token. Ngưỡng tuyệt đối này xấp xỉ một lượt agent thêm: ở các bài nhỏ, riêng một lượt đã hơn 10%, và chạy lại cùng một prompt đã dao động khoảng 12%, nên nếu không có nó thì một lượt kiểm thêm cũng bị tính là thụt lùi. Ở bài lớn, 10% đã lớn hơn ngưỡng này nên 10% quyết định. Thời gian chỉ được báo, không bao giờ làm lượt chạy fail.
- **Lỗi agent:** bất kỳ case nào có lời gọi agent thất bại. `check.py` vẫn chạy trên những gì agent để lại.

Khi tập tiêu chí pass khác baseline theo bất kỳ chiều nào, case đó được chạy lại một lần ngay lập tức và lượt thứ hai được tính. Chỉ thay đổi token thì không chạy lại. Chỉ so sánh cùng một spec runtime.

## Cập nhật baseline

`evals/baseline.json` lưu theo từng spec runtime và case: ngày, kết quả từng tiêu chí, số token và số giây. `--update-baseline` in phần so sánh như thường trước, rồi ghi kết quả được tính của mọi case đã chọn cho runtime đó và thoát với mã 0. Các case khác và runtime khác giữ nguyên. Case có lỗi agent không bao giờ được ghi; lệnh liệt kê nó và thoát với mã 1.

Chỉ cập nhật baseline sau khi bạn đã xem kết quả thay đổi và chủ động chấp nhận nó — không bao giờ để xoá dấu vết một tiêu chí bị mất. Ghi từng runtime một.

## So sánh các kit

`--kit none|qk|superpowers` chạy cùng các case với một kit khác, trên cùng một nền Claude Code cho cả ba: không có skill hay plugin của người dùng (cùng các cờ cô lập với [runner](runner.md#cô-lập)), không MCP ở lượt chỉ đọc, và giữ các skill có sẵn của Claude Code. `none` chỉ nhận việc; `superpowers` nhận việc cùng một bản Superpowers nạp bằng `--plugin-dir` (truyền qua `--superpowers-dir`), để nó tự kích hoạt đúng như thiết kế; `qk` nhận việc cùng skill qk hoặc prompt review của runner. Định dạng đầu ra mà bộ chấm cần (bốn dòng báo cáo, khối `qk-result` và dạng finding) được thêm vào cả ba bằng cùng một câu chữ, nên không kit nào thắng chỉ nhờ định dạng.

```bash
python3 scripts/qk_eval.py --all --runtime claude:claude-opus-5-5 --kit superpowers --superpowers-dir PATH
```

`--kit` chỉ chạy trên runtime `claude`, không bao giờ so sánh với hay cập nhật `baseline.json`, và ghi `"kit"` vào `results.json`.

`--lessons` thêm các [lesson](lessons.md) đang active cho bước của từng case (case review: review; `qk-plan`: plan; skill khác: impl) vào prompt qk. Cờ này không dùng chung với `--update-baseline` hay kit khác `qk`, nên baseline luôn không có lesson; phần so sánh với baseline vẫn chạy. ID lesson đã dùng được ghi vào `results.json` và vào bản ghi eval trong sổ.

## Kết quả trên đĩa

Mỗi lượt chạy ghi vào `$XDG_STATE_HOME/qk-eval/<YYYYmmdd-HHMMSS>-<hex>/` (mặc định `~/.local/state/qk-eval/`):

```text
results.json                  runtime, thời điểm bắt đầu, kết quả được tính của từng case, cờ regression
<case>/run-1/events.jsonl     sự kiện thô của runtime trong lượt chạy
<case>/run-1/final.md         câu trả lời cuối của agent
<case>/run-1/check.json       các tiêu chí đã chấm
<case>/run-1/plan.md          chỉ case review: plan đã duyệt và diff đưa cho reviewer
<case>/run-1/review.diff
<case>/run-2/...              chỉ khi case được chạy lại
```

Repo tạm bị xoá sau khi chấm. Codex cũng giữ home riêng của nó trong thư mục lượt chạy.

Mỗi lượt thử còn đóng góp tóm tắt vào [sổ bằng chứng cục bộ](ledger.md). Khi kết quả đổi làm phát sinh lượt chạy lại, cả hai lượt vẫn được giữ làm bằng chứng. Lỗi ghi sổ chỉ cảnh báo, không đổi kết luận eval.

## Chi phí và giới hạn

Mỗi case là một lượt agent đầy đủ, có thể tốn hàng trăm nghìn token. Chạy một `--case` hoặc `--skill` khi đang thử, và `--all` trước khi chấp nhận một thay đổi. Không có gì chạy trong CI.

Đường dẫn skill trong prompt là đường dẫn tuyệt đối, nên agent vẫn có thể đọc phần còn lại của bản checkout qk, gồm cả `evals/cases/*/check.py` và `hidden/`. Lượt như vậy fail tiêu chí `clean`; agent không sửa được bộ chấm, vì bộ chấm chạy từ bản sao chụp trước lượt. `--update-baseline` không bao giờ ghi một case có lời gọi agent hoặc `check.py` bị lỗi.

Hành vi của harness được phủ bởi [`tests/test_qk_eval.py`](../../tests/test_qk_eval.py), dùng agent giả lập; file này cũng kiểm rằng repo của mỗi case pass test của chính nó và các bộ chấm fail trên bản chưa sửa.
