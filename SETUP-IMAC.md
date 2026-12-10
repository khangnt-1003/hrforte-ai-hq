# Hướng dẫn cài đặt & đồng bộ HRForte AI HQ trên iMac (macOS)

Tài liệu này hướng dẫn chi tiết cách cài đặt **từ A đến Z** bộ quy trình AI Engineering Team (**Antigravity + Claude Code + Codex CLI**) lên máy **iMac công ty**, đảm bảo **100% KHÔNG commit skills cá nhân vào repo công ty** (dùng `.git/info/exclude` cục bộ).

---

## 1. Cấu trúc thư mục chuẩn trên iMac

Đặt `_ai-hq` **cùng cấp** với các repo source code HRForte (đường dẫn nào cũng được, ví dụ `~/Projects/Zigvy/`):

```text
~/Projects/Zigvy/
├── _ai-hq/                 <-- Repo private cá nhân này (chứa roles, templates, skills, scripts)
├── hr-leave-module/        <-- Repo công ty (git status sạch 100%)
├── hrf-back-dnc/           <-- Repo công ty (git status sạch 100%)
├── time-tracker-api/       <-- Repo công ty (git status sạch 100%)
└── hrforte-web-app/        <-- Repo công ty (git status sạch 100%)
```

---

## 2. Cài đặt công cụ nền tảng trên iMac (làm 1 lần)

Mở **Terminal** (hoặc iTerm2 / Warp) trên iMac:

```bash
# 1. Cài Homebrew (nếu chưa có)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 2. Cài GitHub CLI (gh) và đăng nhập
brew install gh
gh auth login
# -> Chọn GitHub.com -> HTTPS -> Login with a web browser

# 3. Cài Antigravity CLI (agy) và đăng nhập tài khoản Google
curl -fsSL https://antigravity.google/cli/install.sh | bash
# (Hoặc: brew install --cask antigravity-cli)
agy
# -> Đăng nhập Google Sign-In theo hướng dẫn trên màn hình, sau đó bấm Ctrl+D Ctrl+D để thoát

# 4. Cài Claude Code CLI và đăng nhập bằng gói Claude subscription
curl -fsSL https://claude.ai/install.sh | bash
claude login

# 5. Cài OpenAI Codex CLI và đăng nhập bằng gói ChatGPT Plus/Pro
npm install -g @openai/codex
codex login

# 6. Mở Antigravity IDE trên iMac (nếu dùng thêm giao diện IDE + Browser QA):
#    - Đăng nhập tài khoản Google của anh
#    - Cài thêm plugin ClickUp từ Plugins Manager nếu muốn đọc task ClickUp trực tiếp
```

---

## 3. Clone `_ai-hq` và chạy Bootstrap 1 lệnh duy nhất

Đi tới thư mục cha đang chứa các repo công ty (ví dụ `~/Projects/Zigvy`):

```bash
cd ~/Projects/Zigvy

# 1. Clone repo private _ai-hq
git clone https://github.com/khangnt-1003/hrforte-ai-hq.git _ai-hq

# 2. Cấp quyền chạy và chạy bootstrap
chmod +x _ai-hq/scripts/*.sh
./_ai-hq/scripts/bootstrap-machine.sh
```

**Script `bootstrap-machine.sh` sẽ tự động làm 4 việc:**
1. Kiểm tra đủ 6 CLI (`git`, `node`, `python3`, `claude`, `codex`, `gh`).
2. Copy **10 Core Skills dùng chung** (`council`, `blast-radius`, `adversarial-review`, `unslop-refactor`, `tdd-characterization`, `verify-runtime`, `session-handoff`, `move-and-repoint`, `safety-guardrails`, `cross-repo-contract`) vào `.agents/skills/` của cả 4 repo.
3. Áp dụng **domain skills riêng** (`repo-overlays/`) cho `hr-leave-module`, `hrf-back-dnc`, `time-tracker-api`.
4. Tự động ghi toàn bộ file vừa cài vào **`.git/info/exclude`** của từng repo công ty + tạo symlink `.claude/skills -> ../.agents/skills`.

### Kiểm chứng sạch 100% trước khi làm việc
```bash
for r in hr-leave-module hrf-back-dnc time-tracker-api hrforte-web-app; do
  echo "=== $r ==="
  git -C ~/Projects/Zigvy/$r status --short
done
```
-> **Không một file skill nào của anh xuất hiện trong `git status`!** Không ảnh hưởng `.gitignore` của team và không bao giờ bị commit nhầm.

---

## 4. (Tùy chọn) Tạo alias ngắn trong `~/.zshrc` để gọi nhanh

Thêm 2 dòng này vào `~/.zshrc`:

```bash
echo 'alias council="~/Projects/Zigvy/_ai-hq/scripts/council.sh"' >> ~/.zshrc
echo 'alias sync-ai="~/Projects/Zigvy/_ai-hq/scripts/sync-skills.sh"' >> ~/.zshrc
source ~/.zshrc
```

---

## 5. Quy trình làm việc hằng ngày trên iMac

```bash
# Bước 1: Tạo thư mục Blackboard cho task ClickUp mới
council init --task-id CU-86eq12345 --title "Fix payroll OT" --mode feature --repos hr-leave-module,hrf-back-dnc

# Bước 2: Điền 00-brief.md -> Chạy `agy` đọc đồng thời các repo & tự tạo 01-research.md + blast-radius
council research --task-id CU-86eq12345

# Bước 3: Chạy Council Debate đủ 3 model:
#   Claude (Round 1 Proposal) -> Codex (Round 1 Critique) -> agy (Round 2 Synthesis + tự sinh 03-plan.md)
council debate --task-id CU-86eq12345
# -> [HUMAN GATE #1]: Anh đọc và duyệt 03-plan.md trước khi AI sửa code

# Bước 4: Triển khai & Verify (Build + Lint + Test + Browser QA)

# Bước 5: Chạy Cross-Model Adversarial Review (chéo 3 chiều: author claude -> codex + agy review)
council review --task-id CU-86eq12345 --author claude
# -> [HUMAN GATE #2]: Anh duyệt 05-review.md & 06-release.md
# -> Commit -> Push -> Deploy (dev -> mia -> map-stag) -> Mở PR vào develop bằng `gh pr create`
```

---

## 6. Đồng bộ 2 chiều giữa máy Windows ở nhà ↔ iMac công ty

- **Khi anh cập nhật skill/role ở 1 máy:**
  ```bash
  cd ~/Projects/Zigvy/_ai-hq
  git add . && git commit -m "chore: update skills" && git push
  ```
- **Khi sang máy còn lại:**
  ```bash
  # Trên iMac:
  cd ~/Projects/Zigvy/_ai-hq && git pull && ./scripts/sync-skills.sh

  # Trên Windows:
  cd e:\Zigvy\_ai-hq ; git pull ; powershell -ExecutionPolicy Bypass -File scripts\sync-skills.ps1
  ```
- **Bảo mật tuyệt đối:** Thư mục `_ai-hq/tasks/` bị `.gitignore` chặn sẵn — toàn bộ spec ClickUp và `review-diff.patch` công ty chỉ nằm cục bộ trên máy iMac, **không bao giờ đẩy lên GitHub cá nhân**.
- **Chuyển task đang làm dở giữa 2 máy:** Chạy skill `session-handoff` để tóm tắt tiến độ + push nhánh code đang làm (`git push origin feat/CU-xxx`) lên GitHub công ty, máy kia `git pull` là làm tiếp được ngay.
