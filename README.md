# HRForte AI Engineering HQ (`_ai-hq`)

Trung tâm điều phối nhóm AI đa-subscription (**Antigravity + Claude Code + Codex CLI**) cho hệ sinh thái HRForte:
- `e:\Zigvy\hr-leave-module` — HRForte Services API (NestJS 11, TypeORM PG/MSSQL, BullMQ, Stripe/Airwallex)
- `e:\Zigvy\hrf-back-dnc` — HRForte Core API (.NET 6 / C#, EF Core PG/MSSQL, 7-country Payroll, MongoDB, Redis)
- `e:\Zigvy\time-tracker-api` — HRForte E-Smart Time API (NestJS 10, TypeORM PG + Mongoose MongoDB, RabbitMQ, BullMQ)
- `e:\Zigvy\hrforte-web-app` — HRForte Web App (React 16.14 + TS/JS + Webpack 5 + Ant Design v4)

## 1. Kiến trúc tổ chức

| Role | Tool / Subscription | File Charter | Nhiệm vụ chính |
|---|---|---|---|
| **Engineering Lead / QA / Release** | Antigravity IDE | `roles/lead-antigravity.md` | Nhận ClickUp task, research đa repo, chốt Plan, code FE, Browser QA, deploy `dev`/`mia`/`map-stag`, tạo PR `develop`. |
| **Principal Architect & Core BE** | Claude Code (`claude`) | `roles/architect-claude.md` | Blast-radius, kiến trúc BE phức tạp (NestJS / .NET Payroll / Dual-DB), TDD/characterization tests, review code do Codex/Antigravity viết. |
| **Adversarial Critic & Edge-Case Hunter** | Codex CLI (`codex`) | `roles/critic-codex.md` | Phản biện thiết kế trước khi code (PG/MSSQL, `CompanyID`, rounding, concurrency), review độc lập diff của Claude/Antigravity, hotfix nhanh. |

## 2. Cài đặt 1 lần trên Windows

```powershell
# 1. Cài Antigravity CLI (agy) và đăng nhập tài khoản Google
irm https://antigravity.google/cli/install.ps1 | iex
agy

# 2. Cài OpenAI Codex CLI (dùng tài khoản ChatGPT Plus/Pro)
npm install -g @openai/codex
codex login

# 3. Cài GitHub CLI để tạo PR vào develop
winget install --id GitHub.cli
gh auth login

# 4. Đồng bộ Core Skills sang toàn bộ 4 repo (ẩn sạch khỏi git status repo công ty)
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\bootstrap-machine.ps1
```

## 3. Vận hành hằng ngày với `council.ps1` (hoặc `council.sh` trên iMac)

```powershell
# 1. Khởi tạo thư mục Blackboard cho task ClickUp (feature hoặc hotfix)
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\council.ps1 init -TaskId CU-86eq12345 -Title "Fix OT calculation" -Mode feature -Repos hr-leave-module,hrf-back-dnc

# 2. Điền 00-brief.md -> Dùng agy đọc đa repo & tự tạo 01-research.md + blast-radius
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\council.ps1 research -TaskId CU-86eq12345

# 3. Chạy Council Debate đủ 3 model (Claude Proposal -> Codex Critique -> agy Synthesis + 03-plan.md)
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\council.ps1 debate -TaskId CU-86eq12345

# 4. [HUMAN GATE #1] Bạn duyệt 03-plan.md -> Triển khai song song theo từng repo (hoặc worktree)

# 5. Sau khi implement + verify pass -> Chạy Cross-Model Review 3 chiều (author claude -> codex + agy review)
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\council.ps1 review -TaskId CU-86eq12345 -Author claude

# 6. [HUMAN GATE #2] Bạn duyệt 05-review.md -> Commit, Push, Deploy (dev -> mia -> map-stag) & PR vào develop

# Xem trạng thái tất cả tasks đang mở
powershell -ExecutionPolicy Bypass -File e:\Zigvy\_ai-hq\scripts\council.ps1 status
```

## 4. Quy tắc vàng bất di bất dịch
1. **Không tự chấm bài mình:** Model viết code không được là reviewer duy nhất.
2. **Tối đa 2 vòng tranh luận:** Không chat dài dòng — chỉ đưa *Assumptions, Risks, Concrete Recommendation*.
3. **2 Human Gates bắt buộc:** Luôn dừng hỏi anh trước khi (1) bắt đầu sửa code từ `03-plan.md` và (2) chạy `git push` / `deploy` / `gh pr create`.
4. **An toàn tuyệt đối:** Không bao giờ merge `deployment/*` ngược vào feature branch; không bao giờ chạy migration/query lên shared/prod DB.
