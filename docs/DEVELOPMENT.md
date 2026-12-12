# 開發、驗證與發行

## 原始碼與安裝

`skill/` 是 repository 工作區，也是唯一的原始碼；初始化時從已驗證的 2.2.3 發行 manifest 取得正式檔案。後續版本在此基線上修正；私密設定始終保留在專用外部路徑。

後續修改先在 `skill/` 完成，通過測試後封裝新版本。本專案不綁定特定 Agent：任何能執行 Python 的 AI Agent 都可依同版安裝指南安裝發行包。開發電腦上為測試而裝的副本（不論由哪一種 Agent 安裝）不屬於本專案，發行流程不會更新它；需要時依安裝指南另行升級，並維持該環境只有一個啟用入口。不要直接修改已發行 ZIP。

`.gitattributes` 對 `skill/` 與 `dist/` 停用文字換行轉換，使首次 Git commit 與已發行內容保持相同位元組。

## Python 環境與測試

在技能探索目錄之外建立 Python 3.11+ 環境，並使用該環境的實際 interpreter 路徑。以下命令從 repository 根目錄執行；`python` 代表選定的 interpreter：

```text
python -m pip install -r requirements-dev.txt
python -m pip check
python -B -X utf8 -m unittest discover -s skill/tests -v
python -B -X utf8 skill/scripts/paper_research.py --capabilities
```

推送到 `main` 或開啟 pull request 時，`.github/workflows/offline-tests.yml` 會在 Windows／Python 3.12 執行同一套離線測試。

2.2.13 的完整 suite 共 702 項；Windows 驗收要求零失敗、錯誤與跳過。其他平台的唯一允許 skip 與原生測試界線見 `skill/references/validation.md`。測試使用合成資料，不需要真實 API Key。

保存 interpreter／依賴版本、來源雜湊、實際測試 log、pass/fail/skip 數。原始證據存於被忽略的 `audits/<日期與任務>/`，僅將去除私密資訊的結果摘要放入 `reports/`。離線通過不能代替遠端 API、訂閱權限或其他電腦的實測。

## 封裝與驗收

依 `skill/references/install-config.md` 的 `manage_skill.py package`／`verify` 指令建立新版本；輸出必須在技能目錄之外。檢查以下事項：

1. 原始碼、版本常數、文件與測試內容相符。
2. 完整 suite 通過，並使用新的暫存解壓副本驗證可攜性。
3. 技能 ZIP manifest 的逐檔 bytes／SHA-256 正確，重封裝可重現。
4. 專用 `.env` 未改；分享檔不包含真實設定值、私鑰、下載文獻、log 或 runtime。
5. 更新 Agent 通用安裝指南及 checksum；分享 ZIP 只含同版指南、技能 ZIP、checksum 三檔。
6. 原有發行包保留。安裝端的唯一入口由接收端依安裝指南檢查，不由發行流程代為處理。

根目錄 `requirements.txt` 引用技能內的 runtime pins；`requirements-dev.txt` 再加入測試依賴，避免維護兩份不同版本清單。前者適合執行工具，後者適合完整回歸。這些直接依賴有固定版本，但不代表所有傳遞依賴均已鎖定。

依專案 `.gitignore` 將新版本發行路徑加入允許清單，再明確 stage 檔案、檢視 diff 與機密掃描。公開 repository 為 `https://github.com/d9148408/iPSE_Paper_Research`；發佈範圍見 [專案結構](PROJECT_LAYOUT.md)。第一次推送須掃描所有可達 Git 歷史與 ZIP 內層，後續推送亦須檢查新增內容。`.gitignore` 不會移除已追蹤檔案或舊 commit 中的機密。不要提交原始 HTTP 回應、搜尋結果、下載 PDF 或本機設定。

單純更新 repository 根目錄說明、相依套件入口及維護文件，不重新封裝已發行版本；`skill/` 的任何變更則須重新驗證並升版。即使只修改技能署名或安裝文件，也應建立新版本及新的 ZIP、指南、校驗檔，保留舊版原檔。保留正式回歸測試；清理 `audits/` 時只移除可重建的快取、已確認與保留發行包一致的解壓副本及不再需要的重複測試結果，保留原始失敗證據與驗證紀錄。不要整體搬動既有 Windows 虛擬環境。
