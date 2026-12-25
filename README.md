# 逃離塔科夫官方資訊 Discord 自動推播機器人

定期透過 **GitHub Actions** 抓取《逃離塔科夫中文Wiki》官方資訊頁（`https://www.eftarkov.com/official-news`），保留簡體中文翻譯內文與官方圖片，以 Discord **Embed 圖文卡片** 自動推送到指定頻道。

## 專案檔案說明

- `scraper.py`：主程式（`requests` + `BeautifulSoup4` 解析頁面、去重並推送至 Discord Webhook）
- `requirements.txt`：Python 相依套件清單
- `.github/workflows/sync_news.yml`：GitHub Actions 工作流程（由外部 `cron-job.org` 定時觸發 `workflow_dispatch` 並自動提交 `last_seen.json`）
- `last_seen.json`：首次執行後自動產生，用來記錄已發送過的「原始动态」連結以防止重複推播

---

## 部署步驟（GitHub Actions）

### 1. 取得 Discord Webhook URL
1. 打開目標 Discord 頻道的 **編輯頻道（齒輪圖示）** → **整合（Integrations）** → **Webhooks**。
2. 點擊 **新 Webhook**，設定名稱與頭像後，點選 **複製 Webhook URL**。

### 2. 設定 GitHub Secret（`DISCORD_WEBHOOK_URL`）
1. 將本專案推送到你的 GitHub Repository。
2. 進入 Repository 頁面的 **Settings** → **Secrets and variables** → **Actions**。
3. 點擊 **New repository secret**：
   - **Name**：`DISCORD_WEBHOOK_URL`
   - **Secret**：貼上剛剛複製的 Discord Webhook URL（**支援多頻道**：用換行或逗號 `,` 分隔多個 Webhook 網址即可同時推播）
4. 點擊 **Add secret** 儲存。

### 3. 開啟 GitHub Actions 寫入權限
為了讓排程能自動將更新後的 `last_seen.json` `git commit` 並 `git push` 回倉庫：
1. 進入 Repository 的 **Settings** → **Actions** → **General**。
2. 捲動到最下方的 **Workflow permissions**。
3. 勾選 **Read and write permissions**，然後點擊 **Save**。

### 4. 手動觸發首次測試
1. 切換到 Repository 上方的 **Actions** 分頁。
2. 左側選擇 **Sync EFTarkov Official News**，點擊右側 **Run workflow**。
3. 可選擇測試開關：
   - `send_latest_on_init`：`true` 可在首次建立 `last_seen.json` 時順便發送最新一則動態。
   - `force_send_latest`：`true` 可無視 `last_seen.json`，強制重發最新一則動態到所有頻道（更換或新增 Webhook 測試專用）。

---

## 本機測試指令

```bash
pip install -r requirements.txt

# 僅測試抓取與解析（不推播、不寫入記錄檔）
python scraper.py --dry-run

# 測試首次發送最新一則動態（需先設定環境變數 DISCORD_WEBHOOK_URL）
python scraper.py --send-latest
```
