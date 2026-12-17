# HRForte AI Engineering HQ (`_ai-hq`)

Điều phối 3 model (**Claude Code**, **Codex CLI**, **Antigravity `agy`**) cho các repo HRForte nằm **cùng cấp**
với thư mục này (trên iMac: `/Users/admin/Public/`):

| Repo | Stack |
|---|---|
| `hr-leave-module` | HRForte Services API: NestJS 11, TypeORM PG/MSSQL, BullMQ, Stripe/Airwallex |
| `hrf-back-dnc` | HRForte Core API: .NET 6, EF Core PG/MSSQL, payroll 12 quốc gia, MongoDB, Redis |
| `time-tracker-api` | E-Smart Time API: NestJS 10, TypeORM PG + Mongoose, RabbitMQ, BullMQ |
| `hrforte-web-app` | Web App: React 16.14, TS/JS, Webpack 5, Ant Design 4, Jest + Playwright |

Danh sách repo, lệnh verify và model cho từng vai nằm ở **`config/repos.json`**. `hr-frontend-app` và `hrforte-tools`
có sẵn trong file đó nhưng đang `enabled: false`; đổi thành `true` nếu muốn quản lý.

**Đọc `docs/ARCHITECTURE.md`** để hiểu flow, bản đồ code và lý do gate không thể bị lách.

## Quy tắc vàng (có cơ chế chặn thật)
1. **Việc thường ngày tự chạy, việc rủi ro mới hỏi anh** (`config/repos.json` "autonomy"): commit, push nhánh
   feature/release, tạo PR, deploy dev/mia/map-stag của thay đổi nhỏ chạy không hỏi. Hỏi khi deploy có thể đổi
   hành vi cũ (migration, entity, auth, payroll, dependency, CI, xoá file, sửa nhiều dòng code cũ), khi AI tự giải
   conflict, force push, merge PR, gate, migration. Kiểm tra trước: `council risk --repo <repo> --rev <branch>`.
2. **2 human gate**: plan (Gate 1) và release (Gate 2). Chỉ anh duyệt được. Approval gắn sha256, nên sửa plan
   hoặc code sau khi duyệt thì approval thành STALE. Khi push, guard so **commit được push** với code đã duyệt.
   Kết quả `--dry-run` không bao giờ được tính là bằng chứng cho Gate 2.
3. **Không tự chấm bài:** model viết code không review code của mình.
4. **Deploy một chiều:** release branch -> `deployment/{dev,mia,map-stag}`. Không bao giờ merge ngược. Deploy xong
   phải checkout lại release branch.
5. Không đọc `.env*`/`*.pem`, không chạy migration/seed lên DB dùng chung, staging hay prod.

## Cài đặt (1 lần mỗi máy)

macOS:
```bash
cd /Users/admin/Public            # thư mục cha chứa các repo
git clone <repo-private-cua-anh> _ai-hq   # nếu chưa có
./_ai-hq/scripts/bootstrap-machine.sh
```
Windows (PowerShell):
```powershell
cd E:\Zigvy
.\_ai-hq\scripts\bootstrap-machine.ps1
```
Bootstrap sẽ: kiểm tra CLI (`git`, `python 3.9+`, `node`, `claude`, `codex`, `agy`, `gh`), sync skills vào mọi repo
**và mọi worktree** (chỉ local, `git status` công ty vẫn sạch), cài guard, kiểm tra skill lỗi thời, và báo repo nào đang
đứng trên `deployment/*`. Chạy lại bao nhiêu lần cũng được.
Sau khi cài guard, **khởi động lại các phiên Claude Code** đang mở để nạp hook.

Tuỳ chọn alias (`~/.zshrc`):
```bash
alias council="/Users/admin/Public/_ai-hq/scripts/council.sh"
alias sync-ai="/Users/admin/Public/_ai-hq/scripts/sync-skills.sh"
```

## Làm việc hằng ngày

```bash
council init  -t CU-86eq12345 --title "Fix OT rounding" --repos hr-leave-module,hrf-back-dnc --lane M --branch khang/fix/CU-86eq12345
#   -> điền tasks/CU-86eq12345/00-brief.md
#   hoặc để AI soạn brief từ yêu cầu:   --request "..." | --request-file yeu-cau.md | --clickup <id|url>
council confirm-brief -t CU-86eq12345  # anh đọc/sửa brief AI soạn rồi xác nhận (bắt buộc trước research)
council next  -t CU-86eq12345          # luôn cho biết bước tiếp theo
council research -t CU-86eq12345       # agy đọc repo -> 01-research.md
council blast  OvertimeRate -t CU-86eq12345   # mọi chỗ tham chiếu symbol ở mọi repo
council debate -t CU-86eq12345         # Claude -> Codex [-> Claude] -> plan
council approve -t CU-86eq12345 --gate plan       # HUMAN GATE 1 (anh gõ yes)
#   ... implement ...
council verify -t CU-86eq12345         # check không sửa file, ghi exit code vào 04-impl-log.md
council review -t CU-86eq12345 --author claude    # codex + agy review song song
council triage -t CU-86eq12345 --id R1-1 --status fixed
council approve -t CU-86eq12345 --gate release    # HUMAN GATE 2
#   commit / push / deploy / PR: tự chạy (Gate 2 đã duyệt đúng code này), rồi báo lại anh
council close  -t CU-86eq12345         # sau khi điền 07-retro.md
council status                         # mọi task, stage, gate, CRITICAL đang mở
council stats                          # model nào bắt bug thật (precision theo triage)
council models                         # model thật của từng profile, chuỗi fallback, ai đang cooldown
council models -t <ID>                 # model nào đã làm bước nào của một task (cả lần fail/fallback)
council doctor --live                  # ping thật từng model + agy usage
council metrics --days 30 --write      # báo cáo hiệu quả (task, reviewer, model, skill, guard) + gợi ý
```

### Chưa có task ClickUp: giao việc thẳng cho nhóm AI
Cách dễ nhất: nói với Claude Code trong repo, ví dụ *"Chạy council cho yêu cầu này, repo hr-leave-module, lane M:
..."*. Claude lưu lời anh vào file, chạy `council init --request-file ...` (task id tự sinh `REQ-<ngày>-<slug>`),
agy soạn `00-brief.md`, Claude đưa anh duyệt; anh sửa rồi xác nhận (`confirm-brief`), sau đó đi đúng flow ở trên.
Tự làm tay: `council init --repos hr-leave-module --request "Thêm cột OT vào payroll report, chỉ PH"`.
Có task ClickUp: nhờ Claude đọc bằng ClickUp connector, hoặc đặt `CLICKUP_API_TOKEN` rồi dùng `--clickup`.

### Ai làm gì
- **Claude Code**: điều phối, code, commit / push / deploy / tạo PR theo chính sách tự động (guard hỏi khi rủi ro).
- **agy**: nghiên cứu, làm lead, code; được commit / push / deploy dev-mia-map-stag **khi anh cho phép** trong phiên agy
  (agy hỏi anh từng lệnh); không bao giờ push nhánh bảo vệ, force push hay merge PR (CLI chặn).
- **Codex**: phản biện, review, có thể code; không ship (CLI chặn) mà bàn giao cho Claude Code.
- Model hết quota: model kế tiếp trong chuỗi làm thay tự động (xem `docs/ARCHITECTURE.md` mục 7).
Windows: thay `council` bằng `.\_ai-hq\scripts\council.ps1`.

Hotfix: `--mode hotfix` (tự chọn lane H: không research, debate ngắn, vẫn 2 reviewer và vẫn đủ 2 gate).

## Đồng bộ giữa 2 máy
- Sửa skill/role/script ở máy A: commit và push `_ai-hq` (repo cá nhân; push lên `main` của repo này guard vẫn hỏi).
- Máy B: `git pull` rồi `./scripts/sync-skills.sh` (hoặc `bootstrap-machine` nếu có thay đổi guard).
- `tasks/` bị `.gitignore`: spec ClickUp và diff công ty không bao giờ lên GitHub cá nhân. Muốn chuyển task dở dang
  sang máy khác thì dùng skill `session-handoff`.

## Phát triển `_ai-hq`
```bash
python3 -m unittest discover -s tests    # toàn bộ test, repo git giả trong thư mục tạm
python3 scripts/check_skills.py          # skill còn khớp repo thật không
python3 scripts/install_guards.py --uninstall   # gỡ guard nếu cần
```
Gửi code công ty cho cả Anthropic, OpenAI và Google: hãy chắc chính sách công ty cho phép.
