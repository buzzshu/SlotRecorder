# 更新流程(同事不用隨身碟,直接線上更新)

更新分兩種,**分開處理**:

| | 內容 | 多久一次 | 怎麼送 |
|---|---|---|---|
| **程式碼更新** | `core/`、`gui.py`、`apps/`、`*.bat`… | 常常 | **git(本文件)**:同事點 `update.bat` 或工具裡「更新」 |
| **Bootstrap / APK** | `apk_cache/`(大檔)、首次環境 | 很少 | 一次性:zip 給全新電腦;app 之後靠 Play/主更新台維持 |

> repo 只放**程式碼**(`.gitignore` 排除 videos/logs/config.json/apk_cache/python/tools)。所以 `git pull` 只有幾 KB,**不會覆蓋同事的錄影、設定、app**。
> repo 是**公開**的(`github.com/buzzshu/SlotRecorder`)→ 同事**免金鑰**直接 pull。

---

## 管理者(buzzliu):每次改版

```
# 改完程式碼、bump core/version.py、寫 CHANGELOG
git add -A && git commit -m "v1.9.x ..." && git push
```

同事端就會看到「有更新」。做新電腦的 bootstrap 包:`python -m core.pack`(整包 zip,含 apk_cache)。

---

## 同事端

- **全新電腦第一次**:
  1. 裝 LDPlayer(模擬器)。
  2. 解壓收到的 zip。
  3. 跑 `install.bat`(連網,自動裝 Python + 套件 + scrcpy + ffmpeg)。
  4. 跑 `setup_git.bat`(把資料夾接上更新庫,免金鑰;需要電腦有 Git for Windows,沒有會提示下載)。
  5. 跑 `run.bat` 開工具。
- **之後更新**:點 `update.bat`,或在工具裡按「更新」(有新版會自動提示)。更新完重開工具即可。
- 你的錄影、設定、模擬器 app 都不受更新影響。

---

## 遊戲 app 改版（強制更新）— v1.26.0 起自動處理

遊戲改版後，舊版會跳「UPDATE TO PLAY / 請更新」，錄不了影。工具現在會：

1. **1 分鐘內認出更新畫面**（不再點 OK、按 BACK、重開 app 空轉）。
2. **自己找新版並安裝**，依序：本機其他模擬器 → **內網安裝檔站** → 已登入 Google 的模擬器開 Play 商店按「更新」。裝好確認版本變大後，自動接著錄。
3. 都找不到 → 這款**暫停**（結束碼 3，不會一直重試），GUI 跳提示說明試過什麼、建議怎麼做。之後有新版就自動解除。

**內網安裝檔站**（`apk_hub/`，跟素材網站同一台 `192.168.138.140`，port 8790）：
- 架設：見 `apk_hub/部署說明_給IT.md`。
- **主更新台**（index 0 登入 Google Play、開自動更新的那台）：在 `config.json` 加 `"apk_hub_token": "<站上 upload_token.txt 的內容>"`。之後它每次開錄或打包，發現快取比站上新就自動上傳。
- **其他電腦**：不用設定（預設網址已填好）。每次開錄前自動檢查，站上較新就下載（檢查 SHA-256 + 簽章跟舊版一致才裝）。
- GUI：「工具 → App 版本／內網安裝檔…」看三種版本，也可手動「從內網拉」「上傳到內網」「解除暫停」。
- 指令：`python -m core.hub status|pull|push`、`python -m core.appupdate --app lightning_link --emu 0`（手動跑一次更新流程）。

> 安裝檔不放 git：repo 是公開的，且一個版本 200–300 MB。
