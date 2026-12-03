# iPSE Paper Research

跨來源學術文獻搜尋、書目整理與合法可取得的 PDF 下載工具。技能採 Agent 通用設計，需由執行環境提供 Python、檔案存取與 HTTPS 能力。

目前版本為 **2.2.5**。本 repository 於 2026-12-04 以正式安裝與已發行技能 ZIP 逐檔一致的內容建立原始碼基線。

2.2.5 修正 Unpaywall 作者匯入與題名變更後不必要重下載，包含 PubMed／PMC 識別碼對應。新增 38 項回歸；原始碼、解壓版與正式安裝各 409 項全過。詳見 [修正與驗證報告](reports/2026-12-04-v2.2.5-release.md)。歷史發行包與審查紀錄保留。

- [技能使用說明](skill/SKILL.md)
- [2.2.5 最終分享包](dist/ipse-paper-research-2.2.5-share.zip)
- [接收端安裝指令](dist/2.2.5/INSTALL_AGENT_zh-TW.md)
- [開發與發行流程](docs/DEVELOPMENT.md)
- [專案資料分工](docs/PROJECT_LAYOUT.md)
- [複審報告索引](reports/README.md)

`skill/` 是版本控制工作區；本機真正啟用的技能仍在使用者 `.agents/skills/ipse-paper-research`。請維持單一註冊入口，不要把 repository 副本再註冊成另一套技能。私密設定沿用使用者 `AppData/Local/ipse-paper-research/.env`，不存放在 repository。

完整測試使用 Python 3.11 以上及 `skill/scripts/requirements-test.txt`。本機測試環境與歷史稽核資料不納入版本控制。詳細命令、原始碼同步及發行前條件見開發文件。
