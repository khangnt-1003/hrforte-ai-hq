# Cài đặt `_ai-hq` trên iMac (macOS)

Mục tiêu: dùng bộ quy trình 3 model trên iMac công ty mà **không commit bất kỳ file cá nhân nào vào repo công ty**
(mọi file cài vào repo đều được ghi trong `.git/info/exclude`, chỉ có tác dụng trên máy này).

## 1. Cấu trúc thư mục
`_ai-hq` nằm **cùng cấp** với các repo. Trên iMac này đó là `/Users/admin/Public/`:
```text
/Users/admin/Public/
├── _ai-hq/              repo cá nhân (roles, templates, skills, scripts, hooks)
├── hr-leave-module/     repo công ty (+ các worktree hr-leave-module-*)
├── hrf-back-dnc/
├── time-tracker-api/
└── hrforte-web-app/
```
Đường dẫn khác cũng được: mọi script tự tìm thư mục cha của `_ai-hq` (`"workspace": ".."` trong `config/repos.json`).

## 2. Công cụ nền (1 lần)
```bash
brew install gh python && gh auth login              # GitHub CLI cho PR
curl -fsSL https://antigravity.google/cli/install.sh | bash && agy     # Antigravity CLI, đăng nhập Google
curl -fsSL https://claude.ai/install.sh | bash && claude              # Claude Code
npm install -g @openai/codex && codex login                            # Codex CLI
```

## 3. Bootstrap
```bash
cd /Users/admin/Public
./_ai-hq/scripts/bootstrap-machine.sh
```
Script làm 5 việc:
1. Kiểm tra CLI.
2. Sync 10 shared skills + overlay vào `.agents/skills/` của mọi repo **và mọi worktree**. Trùng tên với skill công ty
   thì giữ bản công ty. `.claude/skills` được link hoặc mirror.
3. Cài guard: hook Claude Code trong `~/.claude/settings.json` (có backup `settings.json.bak-*`) và house rules trong
   `~/.codex/AGENTS.md` và `~/.gemini/GEMINI.md`.
4. Kiểm tra skill có còn khớp repo thật.
5. In branch của từng checkout và cảnh báo checkout nào đang đứng trên `deployment/*`.

Kiểm chứng repo công ty sạch:
```bash
for r in hr-leave-module hrf-back-dnc time-tracker-api hrforte-web-app; do echo "== $r"; git -C /Users/admin/Public/$r status --short; done
```
Không có file nào của `_ai-hq` được phép xuất hiện ở đây. Những thay đổi anh đang làm dở trên nhánh thì vẫn hiện bình thường.

## 4. Sau khi tạo worktree mới
`council worktree` tự sync skills vào worktree mới. Nếu anh tạo worktree bằng `git worktree add` tay thì chạy
`./_ai-hq/scripts/sync-skills.sh`.

## 5. Gỡ
```bash
python3 /Users/admin/Public/_ai-hq/scripts/install_guards.py --uninstall
```
Skills trong repo là file untracked đã exclude: xoá `.agents/skills/<tên>` là xong.
