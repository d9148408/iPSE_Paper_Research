# 公開倉庫整理與驗證：iPSE Paper Research 2.2.6

日期：2026-12-04。公開目標：[d9148408/iPSE_Paper_Research](https://github.com/d9148408/iPSE_Paper_Research)。此次整理 repository 入口與公開內容，不修改技能版本或覆寫歷史發行包。

## 文件與 Git 範圍

- 重寫 README：16 個來源、無 Key／有 Key 差異、Agent 接入、跨平台 CLI 安裝、唯一外部設定、預檢、搜尋匯出、PDF 證據、S2 匿名／備援、DOI 批次與續跑。
- 新增 API_KEYS.md：16 個設定欄位、官方申請入口與步驟、配額／認證／全文權限的區別；T&F 接入須向出版社確認，不宣稱未知 Token 介面已驗證。
- 新增根目錄 requirements.txt、requirements-dev.txt，引用技能內已驗證版本，避免複製另一套 pins。
- 更新 Git 允許清單、開發文件與專案結構。只上傳程式、正式回歸、文件、整理報告及 2.2.3–2.2.6 發行檔；保留既有 Git 歷史。

公開檔案共 **103 個**：根目錄 6、`skill/` 67、`docs/` 3、`reports/` 10、`dist/` 17。完整範圍見 [PROJECT_LAYOUT.md](../docs/PROJECT_LAYOUT.md)。原始稽核、虛擬環境、搜尋輸出、下載全文與真實設定不納入。

## 清理

| 類別 | 移除檔案 |
|---|---:|
| 與保留發行包逐檔相同的驗證副本 | 1,916 |
| 與保留發行包位元組相同的重複 ZIP | 24 |
| 可重新產生的 bytecode | 31 |
| 已保留原始紀錄的空白 fixture 查詢副本 | 6 |
| 合計 | **1,977** |

共釋放 **31,531,860 bytes（約 30.1 MiB）**。每個檔案均先驗證位置、型別、大小、SHA-256，確認不在追蹤清單或 runtime 內；清理清單保留原路徑與還原來源。原始失敗案例、審查腳本、測試 log、所有 Python 環境與正式測試均保留。空的 `data/` 因工具政策未移除，仍被 Git 忽略。

## 驗證

| 檢查 | 結果 |
|---|---|
| 新 requirements 兩個入口 | 在已安裝驗證環境以 `pip install --dry-run --no-index` 成功解析；沒有修改依賴 |
| 依賴一致性 | `pip check` 通過 |
| 隔離空白設定初始化 | 首次建立、第二次保留原檔皆通過 |
| doctor／capabilities | 通過；沒有讀取真實設定值 |
| Crossref＋OpenAlex、arXiv＋PubMed 全文、S2 匿名備援預檢 | 全部通過 |
| Unpaywall 缺 Email 預檢 | 正確回傳 2，阻擋缺少設定的工作 |
| 文件相對連結 | README 與 docs 共 22 個可解析的本地連結有效 |
| 命令語法 | 10 個 PowerShell 區塊及 1 個 Bash 區塊通過靜態語法檢查 |
| 欄位涵蓋 | 16 個正式設定欄位皆有說明；範本全空值 |
| Git 忽略規則 | 正式檔案可追蹤，設定、私鑰、runtime、輸出與快取均排除 |
| 公開歷史發行包 | 四版內層 manifest、ZIP 與指南 checksum 全部通過 |
| 原始碼及正式安裝 | 67 個檔案逐檔 SHA-256 與整理前相同 |
| 所有本機歷史交付 | 37 個交付檔逐檔 SHA-256 未變 |
| 指定私密設定 | SHA-256 未變，維持唯一外部路徑 |
| 正式技能探索位置 | `.agents` 僅一個本技能，另一使用者技能根目錄無同名安裝 |

本次驗證使用 Windows / Python 3.12.5。Bash 只做語法檢查，沒有宣稱在 macOS／Linux 實際安裝；pip dry-run 使用既有環境，不宣稱從空白電腦完成線上依賴下載。各 API Key 或文章訂閱權限也未因此重新驗證。

本次另以隔離空白 HOME、阻擋真實設定讀取及離線網路防護重跑全部回歸：**451 / 451 通過**，failures、errors、skips、expected failures、unexpected successes 均為 0，耗時 423.467 秒。來源為本次保持原位元組的 `skill/`，不依賴待公開的 GitHub 遠端或真實 API Key。

## 公開前機密檢查

檢查所有既有可達 Git 歷史的 159 個 blob 與 commit message，以及本次公開檔案；展開 24 個歷史／工作樹內外層 ZIP。已知私密設定值、其編碼變形、先前撤銷 Token 雜湊、常見 Token／私鑰格式及機器專屬路徑均未命中。掃描器輸出只含計數與路徑，不輸出設定值。

保留正常 Git 作者／commit 資訊。上述掃描有明確範圍，不保證辨識所有未知憑證；後續新增內容仍需檢查。公開內容只包含空值環境範本，未上傳實際 `.env`。

此次原始證據與清理還原清單留在被忽略的 `audits/20261204-public-repository/`；此報告提供可公開摘要。
