# Kiến trúc & luồng code của `_ai-hq`

Tài liệu này dành cho **cả người lẫn AI**: đọc xong là biết một task đi qua những bước nào, file nào làm gì,
state nằm ở đâu, và chỗ nào chặn thật (không chỉ là lời dặn).

## 1. Luồng một task

```mermaid
flowchart TD
    A[council init<br/>tasks/ID/ + meta.json + templates] --> Q{có --request /<br/>--request-file / --clickup?}
    Q -- không --> B[Bạn điền 00-brief.md]
    Q -- có --> I[agy soạn nháp 00-brief.md<br/>từ 00-request.md]
    I --> CB{{Bạn sửa + council confirm-brief}}
    CB --> C
    B --> C{lane có research?<br/>M, L}
    C -- có --> D[council research<br/>agy đọc repo read-only -> 01-research.md]
    C -- không: S, H --> E
    D --> E[council debate<br/>Claude proposal -> Codex critique<br/>-> Claude rebuttal nếu lane L hoặc REDESIGN<br/>-> agy/Claude synthesis -> 03-plan.md]
    E --> G1{{HUMAN GATE 1<br/>council approve --gate plan<br/>lưu sha256 của 03-plan.md}}
    G1 --> F[Implement theo plan]
    F --> V[council verify<br/>check không sửa file, theo config/repos.json<br/>ghi exit code vào 04-impl-log.md]
    V -- FAIL --> F
    V -- PASS --> R[council review --author X<br/>2 model khác review song song<br/>-> 05-review.md + findings.json]
    R -- CRITICAL mở --> T[sửa + council triage] --> V
    R -- 0 CRITICAL --> G2{{HUMAN GATE 2<br/>council approve --gate release<br/>lưu sha review + fingerprint code từng repo}}
    G2 --> P[Claude Code hoặc agy được anh cho phép: commit -> push -> deploy dev/mia/map-stag -> PR<br/>tự chạy vì Gate 2 đã duyệt đúng code này; guard chỉ hỏi khi có conflict / force push<br/>Codex chỉ bàn giao]
    P --> X[07-retro.md -> council close]
```

Mỗi bước gọi model đều đi qua chuỗi fallback (mục 7): model hết quota thì model kế tiếp làm thay.

`council next --task-id ID` luôn tính stage hiện tại từ file + `meta.json` (không lưu stage riêng nên không bao giờ lệch).
`next` và `approve --gate release` dùng chung **một** bộ đánh giá (`release_problems`), nên `next` không bao giờ
dẫn tới Gate #2 khi gate sẽ từ chối. Gate #2 bị chặn khi:
- số reviewer chưa đủ theo lane **hiện tại**. Nâng lane (S→M, S→L, M→L, H→L) bằng `council update --lane` sẽ
  thu hồi gate, cất review cũ vào `review_superseded`, và yêu cầu làm lại research / debate / review theo lane mới;
- review cũ hơn `00-brief.md` / `03-plan.md` hiện tại;
- brief có AC (`- [ ] AC1: ...`) mà reviewer không báo đủ từng AC với status covered|partial|missing: review đó không
  được tính. Có AC "missing" cũng chặn;
- trong cùng một repo vừa có thay đổi nhạy cảm (migration, auth, payroll...) vừa không có test nào chạy
  (NO-TESTS / NOT-RUN), mà chưa có dòng evidence `- <việc> (<repo>): PASS | <cách> | <kết quả>`. TODO / pending /
  FAIL / "not tested" không được tính;
- UI web-app đổi mà chưa có dòng `- Browser QA: PASS | ...`.

Gate #1 khoá cả `03-plan.md` lẫn `00-brief.md`: sửa brief sau khi duyệt thì plan thành STALE. Gate #2 (cũng là
thứ guard kiểm tra trước khi ship) thành STALE khi:
- brief hoặc plan khác bản lúc duyệt, kể cả khi Gate #1 đã được duyệt lại;
- một lần verify thật **sau** khi duyệt bị fail, dù code không đổi;
- evidence bắt buộc nay bị thiếu (`Task.evidence_problems`, cùng hàm mà `council next` dùng), trừ rủi ro anh đã
  chấp nhận lúc duyệt. Mỗi hạng mục evidence (theo nhãn) chỉ lấy dòng **mới nhất**: PASS rồi FAIL là chặn, FAIL rồi
  PASS là qua, còn dòng mới nhất là pending/TODO thì không tính;
- lần verify gần nhất không phủ đủ mọi repo của task (verify lại riêng một repo sau khi duyệt).

Verify / review `--dry-run` không bao giờ thay thế kết quả thật, và reviewer luôn được xem lần verify thật gần nhất.
Số vòng review (và ID finding `R<n>-<k>`) không bao giờ bị dùng lại. Một finding được vòng sau báo nặng hơn sẽ lấy
severity cao nhất; nếu trước đó đã triage wontfix/false_positive thì được mở lại để quyết định lại. Mỗi lệnh ghi lên một
task giữ file `tasks/<ID>/.lock`. `meta.json` có số `rev`, nên hai lệnh chạy cùng lúc không thể âm thầm ghi đè lên
nhau.

## 2. Lane: chọn độ nặng theo blast radius

| Lane | Khi nào | Research | Debate | Reviewer |
|---|---|---|---|---|
| S | 1 repo, không đổi contract/schema/payroll/auth | không | proposal + critique (plan = proposal) | 1 |
| M | mặc định | có | proposal + critique + synthesis (agy) | 2 |
| L | cross-repo, schema, payroll/thuế, tiền, auth | có | M + vòng rebuttal của Claude | 2 |
| H | hotfix production | không | proposal + critique + synthesis (Claude) | 2 |

## 3. Bản đồ code

| File | Vai trò |
|---|---|
| `config/repos.json` | **Nguồn sự thật duy nhất**: repo nào được quản lý, lệnh verify từng repo (không bao giờ `--write/--fix`), branch bảo vệ, model nào đóng vai gì. |
| `scripts/hqlib.py` | Thư viện chung: đường dẫn, git helpers, `Task` (đọc/ghi `meta.json`), `safe_write` (không ghi đè file bạn đã sửa hoặc plan đã duyệt), `gate_state` (PENDING/APPROVED/STALE), `Snapshot` (một ảnh nhất quán của checkout: file đổi, patch, fingerprint; bỏ file secret), `code_fingerprint` (working tree hoặc một commit). |
| `scripts/council.py` | CLI chính: `init (--request/--request-file/--clickup) confirm-brief update research debate approve revoke verify review triage blast risk next status stats models doctor metrics close worktree`. |
| `scripts/models.py` | Gọi model: profile (CLI + tham số + họ model), chuỗi fallback theo vai, nhận diện hết quota -> cooldown -> model kế tiếp, chọn reviewer độc lập, ghi `tasks/_metrics/model-runs.jsonl`. |
| `scripts/metrics.py` | `council metrics`: đo hiệu quả (task, độ chính xác reviewer, model lỗi/hết quota, skill được dùng ở Claude/Codex/agy, quyết định của guard) + gợi ý. |
| `scripts/sync_skills.py` | Copy shared skills + overlay vào **mọi checkout và worktree**, ghi `.git/info/exclude`, không bao giờ đè file company đang track, dọn skill đã bỏ. `--check` chỉ báo skill thiếu/cũ theo từng checkout (exit 1 = cần sync). Manifest lưu hash nội dung: skill không đổi thì bỏ qua, skill bị sửa tay trong checkout thì cảnh báo, và luôn copy sang thư mục tạm rồi mới swap (không bao giờ để skill dở dang). |
| `scripts/install_guards.py` | Cài hook Claude Code + deny đọc `.env`/`*.env`/key; Codex: cấm commit/push/merge/deploy.sh/PR/gate (`~/.codex/rules/ai-hq.rules`); agy: cấm push nhánh bảo vệ, force push, viết lại lịch sử, merge PR, gate (`permissions.deny`), còn commit/push/deploy thì agy hỏi anh; house rules vào `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`. Có `--uninstall`. |
| `scripts/check_skills.py` | Phát hiện skill lỗi thời: lệnh `yarn/npm` không tồn tại, đường dẫn không còn, description không nói "Use when". |
| `scripts/bootstrap.py` | Cài máy 1 lệnh: check CLI -> sync -> guards -> check skills -> báo branch từng repo. |
| `hooks/guard.py` | Hook Claude Code, theo chính sách tự động (`config/repos.json` "autonomy"). `PreToolUse(Bash)`: ALLOW commit/push nhánh feature, PR, deploy dev/mia/map-stag khi thay đổi nhỏ (`hqlib.change_risk`); ASK deploy rủi ro, conflict do AI giải, force push, merge PR, gate, migration, lệnh phá huỷ; DENY merge ngược `deployment/*`, push thẳng develop/main, push/deploy khi Gate 2 chưa duyệt đúng code, đọc secret. Áp cả cho `deploy.sh` của repo. `SessionStart`: cảnh báo đang đứng trên `deployment/*` + stage task. |
| `*.sh` / `*.ps1` | Wrapper mỏng gọi Python (cùng một logic trên macOS và Windows). |
| `roles/` | Charter cho từng model (đều có "đọc code thật, cite file:line" + house rules). |
| `templates/` | 00..07 cho blackboard. |
| `shared-skills/`, `repo-overlays/` | Skills sync vào repo công ty (chỉ local). |
| `tests/` | `python3 -m unittest discover -s tests`: repo git giả trong thư mục tạm, không đụng repo thật. |

## 4. State của một task (`tasks/<ID>/`, git-ignored)

```
meta.json            state máy duy nhất: rev, lane, repos, branches, gates{plan,release}, verify, review, history
00..07-*.md          tài liệu cho người và model
prompts/ raw/ logs/  prompt gửi model, câu trả lời gốc, stdout/stderr + exit code từng lần gọi
review/round-N/      patch từng repo (fork point -> working tree, gồm cả file chưa commit) + report
findings.json        sổ finding qua các vòng, trạng thái triage (dùng cho Gate 2 và `council stats`)
verify/<stamp>/      log từng check
blast/               kết quả `council blast`
```

## 5. Vì sao gate không thể "lách"

- Approval lưu **sha256** của `03-plan.md`, của `05-review.md`, và **fingerprint code** của *mọi* repo trong task.
  Fingerprint = sha256 của danh sách (path, status, mode, blob) giữa fork point và working tree (gồm file untracked),
  chụp bằng một index tạm (`hqlib.Snapshot`), nên patch gửi reviewer, kết quả verify và fingerprint luôn cùng một
  "ảnh". Repo không đổi gì có fingerprint `empty`. Sửa plan hoặc code sau khi duyệt thì gate thành `STALE`.
  Riêng `git commit` đúng code đã duyệt không đổi fingerprint, nên duyệt xong vẫn commit được.
- Gate 2 chỉ mở khi: plan còn APPROVED; `verify` gần nhất pass, phủ đủ repo, đúng code hiện tại; `review` gần nhất
  đủ số reviewer trả JSON hợp lệ theo lane, đúng code hiện tại; không còn CRITICAL mở. Code đổi **trong lúc** verify
  chạy thì lần verify đó bị đánh FAIL. Chạy `--dry-run` **không bao giờ** được tính là bằng chứng.
  `--accept-risk "<lý do>"` cho phép vượt có ghi lại; CRITICAL được chấp nhận lúc đó được lưu tên, CRITICAL mở lại
  hoặc mới thì approval thành STALE. Revoke plan thì release cũng mất.
- `council approve` chỉ chạy khi có người gõ `yes` trong terminal (hoặc `--yes`). Nếu AI gọi, guard hook bắt **hỏi bạn**.
- Khi push, guard tính fingerprint của **chính commit được push** (không phải working tree) và so với code đã duyệt.
  Vì vậy commit một nội dung khác (ví dụ stage khác working tree) rồi push sẽ bị **từ chối**. Push không có refspec
  được giải theo `remote.<r>.push` / `@{push}`; `+refspec` được coi là force.
- **Chính sách tự động (anh quyết định 16/12/2026):** việc thường ngày chạy không hỏi; chỉ hỏi khi thay đổi có thể
  làm đổi hành vi cũ hoặc khó đảo ngược. Cụ thể:
  - Tự chạy: `git commit` và `git push` nhánh feature/release, `gh pr create`, deploy (merge + push) vào
    `deployment/{dev,mia,map-stag}` nếu `change_risk` không thấy lý do, hoặc nếu Gate 2 đã duyệt đúng code đó.
  - `change_risk` (cũng là `council risk`) báo rủi ro khi: đụng migration/entity/auth/payroll/dependency/CI/Docker/
    appsettings, xoá file cũ, sửa hoặc xoá quá 40 dòng code đã có (không tính test/docs), hoặc quá 40 file.
  - Push vào `deployment/*` chỉ tự chạy khi mọi commit mới là merge sạch của nhánh "thường"; commit trực tiếp trên
    nhánh deploy hay merge có conflict do AI giải thì hỏi.
  - Vẫn hỏi: gate, migration, `gh pr merge/close`, force push, `reset --hard`, `clean -f`, xoá nhánh, môi trường khác.
  - Tắt bớt tự động: đặt `auto_commit` / `auto_push` / `auto_pr_create` = false hoặc bớt `auto_deploy_envs`.
- Guard không bị lách bằng `bash -c`, `sh -c`, `eval`, `$(...)`, backtick, `( ... )`, `env`/`xargs`/`timeout`, git alias
  (alias `!shell` luôn hỏi), hay dấu `#`. Lệnh không phân tích chắc chắn được mà có dính commit/push/merge/PR/approve
  thì **hỏi**. Guard lỗi, hoặc `meta.json` của task hỏng, cũng **hỏi** chứ không im lặng cho qua.

**Ai được ship:** Claude Code (guard ở trên). **agy** được commit / push / deploy dev-mia-map-stag khi anh cho phép
trong phiên agy (agy tự hỏi anh từng lệnh chưa nằm trong allow), phải chạy `council risk` trước khi merge deploy và
hỏi anh nếu exit 3; CLI của agy cấm push nhánh bảo vệ, force push, rebase, `reset --hard`, xoá nhánh, merge PR, gate.
**Codex** không ship: execpolicy `~/.codex/rules/ai-hq.rules` cấm commit/push/merge/rebase/cherry-pick, `deploy.sh`,
`gh pr`, `clean`, `stash drop`, `council approve/confirm-brief`; nó bàn giao cho Claude Code.
Giới hạn: luật Codex/agy so theo tiền tố lệnh, nên dạng `git -C <dir> push` không khớp; phần đó dựa vào house rules.
Khi chạy qua `council` thì cả hai luôn read-only (`codex exec -s read-only`, `agy --mode plan`).

## 6. Mọi model đều đọc được code

Khi `council` gọi model:
- Claude: `claude -p --add-dir <repo...> <task> --allowedTools Read Grep Glob Bash(git diff/log/show/grep/blame:*) ... --disallowedTools Edit Write`.
- Codex: `codex exec -s read-only -C <repo đầu tiên>` (sandbox read-only đọc được mọi repo).
- agy: `agy -p ... --mode plan --add-dir <repo...> --add-dir <task>`.

Prompt nào cũng có khối `CODE ACCESS` liệt kê đường dẫn repo, branch, **mọi** skill đã cài trong checkout (của repo + của
_ai-hq; tối đa 6 skill liên quan nhất được đánh dấu kèm mô tả, chọn theo từ khoá trong title/brief), và cách trace flow
(entrypoint -> service -> query/queue -> consumer/repo khác) kèm yêu cầu cite `file:line`.
Smoke test ngày 2026-12-11: cả 3 CLI đọc đúng `time-tracker-api/package.json`, repo vẫn sạch.

## 7. Quản lý model và khi một model hết quota

- **Profile** = CLI + tham số + họ model (`config/repos.json` -> `models.profiles`). Mặc định: `claude`, `codex`,
  `agy` (Gemini), `agy-claude` (Claude chạy bằng quota của Antigravity).
- **Vai** (architect, critic, lead) có **chuỗi fallback** (`models.roles`). Model đầu tiên sẵn sàng sẽ làm.
- Một model báo hết quota / rate limit (`usage limit`, `429`, `quota`, `resource exhausted`...) thì bị **cooldown**
  (mặc định 60 phút, dùng chung cho mọi task, lưu ở `tasks/_state/models.json`) và **model kế tiếp làm thay ngay**
  trong cùng lệnh. Lỗi khác cũng chuyển model kế tiếp nhưng không cooldown.
- **Độc lập vẫn giữ**: critic không bao giờ là profile của architect và ưu tiên họ khác; reviewer không bao giờ dùng
  CLI của tác giả, ưu tiên họ khác. Chỉ còn model cùng họ thì vẫn chạy nhưng ghi rõ "weaker independence" trong
  `02-debate.md` / `05-review.md`.
- Hết sạch model: lệnh dừng với thông báo rõ, prompt đã lưu ở `prompts/` để chạy tay hoặc chạy lại sau.
- Lệnh: `council models` (model thật của từng profile: `--model` của profile, hoặc model mặc định trong cấu hình
  của CLI; agy không báo model mặc định nên nên ghim bằng `--model`), `council models -t <ID>` (bước nào do model
  nào làm, kể cả lần fail rồi fallback; ghi trong `tasks/_metrics/model-runs.jsonl` và dòng đầu mỗi log),
  `council models --reset`, `council doctor [--live]`
  (CLI nào có, `agy usage`, ping thật từng model).
- Lỗi tạm thời (overloaded, 429, rate limit) chỉ cho model nghỉ 5 phút; hết quota thật mới nghỉ 60 phút. Chỉ phần
  lỗi cuối log được quét, nên một câu trả lời *nói về* quota không bị coi là lỗi.
- Việc commit/push/deploy không phụ thuộc quota của Codex/agy: Claude Code luôn làm được.

## 8. Đo hiệu quả (`council metrics`)

Nguồn đều ở máy local, chỉ đọc: `tasks/*` (task, findings, triage), `tasks/_metrics/model-runs.jsonl` (mỗi lần gọi
model: ok/quota/lỗi/thời gian), `tasks/_metrics/guard.jsonl` (hook hỏi/chặn theo loại, **không** lưu nội dung lệnh),
log phiên của Claude Code, Codex và agy (skill nào thật sự được mở). Phiên sửa chính `_ai-hq` không được tính.
Báo cáo kết thúc bằng gợi ý: skill không ai dùng, reviewer nhiều báo động giả, model hay hết quota, task bị kẹt.

## 9. Quan hệ với skills của repo công ty (không trùng việc)

| Việc | Repo đã có | `_ai-hq` làm gì |
|---|---|---|
| Quy trình feature | `feature-spec-to-code` (hrforte-web-app, file `context.md`) và GitHub Spec Kit (hr-leave-module, `specs/NNN-<slug>/`) | Nếu feature đã có thư mục spec thì skill đó làm chủ gate. Council chỉ làm ý kiến đa model (debate/review). |
| Review | `hrf-review` (hr-leave-module) | `adversarial-review`/`council review` gọi model khác và yêu cầu áp checklist của `hrf-review`. |
| Verify | `verify` (hr-leave-module) | `verify-runtime` = chạy lệnh không sửa file cho mọi repo + ghi bằng chứng; checklist "đã làm đủ plan" vẫn theo `verify`. |
| Refactor | `refactor` (hr-leave-module) | `unslop-refactor` nhường `refactor` khi tái cấu trúc giữ hành vi. |
| Deploy | `deploy` (hr-leave-module, web-app; web-app qua `deploy.sh`) | Không có skill deploy riêng; guard áp chính sách tự động cho cả lệnh git lẫn `deploy.sh commit/merge/push/resolve-done`. |

Trùng **tên** thì `sync_skills` giữ bản của công ty và cảnh báo. Muốn bỏ một shared skill cho một repo, thêm
`"skip_shared_skills": ["ten-skill"]` vào repo đó trong `config/repos.json`.
