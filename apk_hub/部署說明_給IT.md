# SlotRecorder 內網安裝檔站：部署說明（給 IT）

## 這是什麼
SlotRecorder（老虎機錄影工具）用的**遊戲安裝檔中繼站**。
- 遊戲 app 改版時，舊版會跳「必須更新」的畫面，錄不了影。
- 沒有登入 Google 的錄影電腦沒辦法自己更新，所以由一台「主更新台」把新版安裝檔上傳到這裡，其他錄影電腦再自動從這裡下載。
- 純 Python 標準函式庫，不需要資料庫、IIS 或額外套件。
- 每款 app 只保留最新 2 個版本，一款約 200–300 MB，總共約 1–2 GB。

## 部署方式（跟素材網站 8780 一樣，建議放同一台 `192.168.138.140` JLRD02-SharePC）
1. **搬檔案**：把整個 `apk_hub` 資料夾放到那台電腦，例如 `D:\slot_apk_hub\`。資料夾裡要有：
   `serve_apk.py`、`apksig.py`、`start_hub.bat`、`安裝成內網服務.ps1`。
2. **先試跑（選用）**：雙擊 `start_hub.bat`，視窗開著服務就在。用瀏覽器開 `http://127.0.0.1:8790/`，看得到「SlotRecorder 內網安裝檔站」就是正常的。確認後關掉視窗。
3. **防火牆＋開機自動啟動**：在 `安裝成內網服務.ps1` 上按右鍵，用**系統管理員身分**「以 PowerShell 執行」。
   - 會開放 8790 port（只限同網段）、建立開機自動啟動的排程工作（不用登入也會跑，掛掉自動重啟）。
   - 其他網段的電腦也要用：`powershell -ExecutionPolicy Bypass -File .\安裝成內網服務.ps1 -Remote 192.168.0.0/16`
4. **上傳密碼**：第一次啟動時會在資料夾裡產生 `upload_token.txt`。**把內容交給 buzzliu**，只填在主更新台，其他電腦不需要。

## 行為與安全
- 讀取（下載）不需要密碼；只提供 `data\` 裡的安裝檔和清單，不列資料夾、不提供其他檔案。
- 上傳需要密碼（`X-Token`）。每個檔案都會比對 SHA-256，不完整就丟掉。
- 新版本必須**版本號比較大**，而且**簽章憑證跟上一版一樣**才會發布；不一樣就拒絕，並在視窗記下兩邊的憑證指紋。錄影電腦下載後也會再檢查一次簽章。
- **只開放公司內網**，不要對外公開。安裝檔的著作權屬於遊戲公司，只做內部測試用。

## 驗收
- `http://<這台 IP>:8790/` 看得到狀態頁（一開始是「還沒有任何安裝檔」）。
- 主更新台上傳後，狀態頁出現 Lightning Link（`com.productmadness.lightninglink`）的版本號。
- 其他錄影電腦的 SlotRecorder：選單「工具 → App 版本／內網安裝檔」看得到「內網版本」。

## 停用
`Unregister-ScheduledTask -TaskName SlotRecorderApkHub`；移除防火牆：`Remove-NetFirewallRule -DisplayName 'SlotRecorderApkHub 8790'`
