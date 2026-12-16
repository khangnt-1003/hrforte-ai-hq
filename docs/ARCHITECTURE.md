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
    G2 --> P[Claude Code: commit -> push -> deploy dev/mia/map-stag -> PR<br/>MỖI lệnh đều hỏi bạn trước - guard hook<br/>Codex/agy bị chặn, chỉ bàn giao]
    P --> X[07-retro.md -> council close]
```

Mỗi bước gọi model đều đi qua chuỗi fallback (mục 7): model hết quota thì model kế tiếp làm thay.

`council next --task-id ID` luôn tính stage hiện tại từ file + `meta.json` (không lưu stage riêng nên không bao giờ lệch).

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
| `scripts/council.py` | CLI chính: `init (--request/--request-file/--clickup) confirm-brief research debate approve revoke verify review triage blast next status stats models doctor metrics close worktree`. |
| `scripts/models.py` | Gọi model: profile (CLI + tham số + họ model), chuỗi fallback theo vai, nhận diện hết quota -> cooldown -> model kế tiếp, chọn reviewer độc lập, ghi `tasks/_metrics/model-runs.jsonl`. |
| `scripts/metrics.py` | `council metrics`: đo hiệu quả (task, độ chính xác reviewer, model lỗi/hết quota, skill được dùng ở Claude/Codex/agy, quyết định của guard) + gợi ý. |
| `scripts/sync_skills.py` | Copy shared skills + overlay vào **mọi checkout và worktree**, ghi `.git/info/exclude`, không bao giờ đè file company đang track, dọn skill đã bỏ (manifest). |
| `scripts/install_guards.py` | Cài hook Claude Code + deny đọc `.env`; chặn commit/push/merge/PR ở Codex (`~/.codex/rules/ai-hq.rules`) và agy (`permissions.deny`); house rules vào `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`. Có `--uninstall`. |
| `scripts/check_skills.py` | Phát hiện skill lỗi thời: lệnh `yarn/npm` không tồn tại, đường dẫn không còn, description không nói "Use when". |
| `scripts/bootstrap.py` | Cài máy 1 lệnh: check CLI -> sync -> guards -> check skills -> báo branch từng repo. |
| `hooks/guard.py` | Hook Claude Code. `PreToolUse(Bash)`: ASK commit/push/deploy/PR/approve, DENY merge ngược `deployment/*`, push thẳng develop/main, push khi Gate 2 chưa duyệt hoặc STALE, đọc `.env`. `SessionStart`: cảnh báo đang đứng trên `deployment/*` + stage task. |
| `*.sh` / `*.ps1` | Wrapper mỏng gọi Python (cùng một logic trên macOS và Windows). |
| `roles/` | Charter cho từng model (đều có "đọc code thật, cite file:line" + house rules). |
| `templates/` | 00..07 cho blackboard. |
| `shared-skills/`, `repo-overlays/` | Skills sync vào repo công ty (chỉ local). |
| `tests/` | `python3 -m unittest discover -s tests`: repo git giả trong thư mục tạm, không đụng repo thật. |

## 4. State của một task (`tasks/<ID>/`, git-ignored)

```
meta.json            state máy duy nhất: lane, repos, branches, gates{plan,release}, verify, review, history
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
- Mọi `git commit`, `git push`, merge vào `deployment/*`, `gh pr create` đều **hỏi bạn** (kể cả ngoài council).
- Guard không bị lách bằng `bash -c`, `sh -c`, `eval`, `$(...)`, backtick, `( ... )`, `env`/`xargs`/`timeout`, git alias
  (alias `!shell` luôn hỏi), hay dấu `#`. Lệnh không phân tích chắc chắn được mà có dính commit/push/merge/PR/approve
  thì **hỏi**. Guard lỗi, hoặc `meta.json` của task hỏng, cũng **hỏi** chứ không im lặng cho qua.

**Chỉ Claude Code được commit / push / deploy / tạo PR**, vì chỉ nó có hook hỏi anh trước từng lệnh.
Codex và agy viết/review code rồi bàn giao. Hai CLI này bị chặn bằng cơ chế của chính chúng: Codex qua execpolicy
`~/.codex/rules/ai-hq.rules` (`git commit/push/merge/rebase/cherry-pick`, `reset --hard`, `branch -D`, `gh pr create/merge`
= forbidden), agy qua `permissions.deny` trong `~/.gemini/antigravity-cli/settings.json`; kèm house rules dạng chỉ dẫn.
Giới hạn: luật Codex/agy so theo tiền tố lệnh, nên dạng `git -C <dir> push` không khớp; phần đó dựa vào house rules.
Khi chạy qua `council` thì cả hai luôn read-only (`codex exec -s read-only`, `agy --mode plan`).

## 6. Mọi model đều đọc được code

Khi `council` gọi model:
- Claude: `claude -p --add-dir <repo...> <task> --allowedTools Read Grep Glob Bash(git diff/log/show/grep/blame:*) ... --disallowedTools Edit Write`.
- Codex: `codex exec -s read-only -C <repo đầu tiên>` (sandbox read-only đọc được mọi repo).
- agy: `agy -p ... --mode plan --add-dir <repo...> --add-dir <task>`.

Prompt nào cũng có khối `CODE ACCESS` liệt kê đường dẫn repo, branch, skill riêng của repo, và cách trace flow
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
- Lệnh: `council models` (vai, chuỗi, ai đang cooldown), `council models --reset`, `council doctor [--live]`
  (CLI nào có, `agy usage`, ping thật từng model).
- Việc commit/push/deploy không phụ thuộc quota của Codex/agy: luôn do Claude Code làm.

## 8. Đo hiệu quả (`council metrics`)

Nguồn đều ở máy local, chỉ đọc: `tasks/*` (task, findings, triage), `tasks/_metrics/model-runs.jsonl` (mỗi lần gọi
model: ok/quota/lỗi/thời gian), `tasks/_metrics/guard.jsonl` (hook hỏi/chặn theo loại, **không** lưu nội dung lệnh),
log phiên của Claude Code, Codex và agy (skill nào thật sự được mở). Phiên sửa chính `_ai-hq` không được tính.
Báo cáo kết thúc bằng gợi ý: skill không ai dùng, reviewer nhiều báo động giả, model hay hết quota, task bị kẹt.

## 9. Quan hệ với skills của repo công ty (không trùng việc)

| Việc | Repo đã có | `_ai-hq` làm gì |
|---|---|---|
| Quy trình feature | `feature-spec-to-code` (hr-leave-module, web-app) | Nếu feature đã có `state.json` thì fsc làm chủ gate. Council chỉ làm ý kiến đa model (debate/review). |
| Review | `hrf-review` (hr-leave-module) | `adversarial-review`/`council review` gọi model khác và yêu cầu áp checklist của `hrf-review`. |
| Verify | `verify` (hr-leave-module) | `verify-runtime` = chạy lệnh không sửa file cho mọi repo + ghi bằng chứng; checklist "đã làm đủ plan" vẫn theo `verify`. |
| Refactor | `refactor` (hr-leave-module) | `unslop-refactor` nhường `refactor` khi tái cấu trúc giữ hành vi. |
| Deploy | `deploy` (hr-leave-module, web-app) | Không có skill deploy riêng; council chỉ gate + guard hỏi từng bước. |

Trùng **tên** thì `sync_skills` giữ bản của công ty và cảnh báo. Muốn bỏ một shared skill cho một repo, thêm
`"skip_shared_skills": ["ten-skill"]` vào repo đó trong `config/repos.json`.
