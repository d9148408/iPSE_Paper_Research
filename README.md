# iPSE Paper Research

跨來源學術文獻搜尋、書目整理與合法可取得的 PDF 下載工具，提供 Python CLI 與 Agent 通用技能說明。適用化工、工程、醫學、資訊等跨領域文獻探索，也可用 DOI 清單建立可追溯的書目與全文資料集。

本技能由 **逢甲大學化工系 智慧程序系統工程實驗室（莊曜禎老師）** 開發。

**目前技能版本：2.2.14。** Python 3.11 以上；建議獨立虛擬環境。支援 Windows、macOS、Linux 的執行介面；本版完整驗收在 Windows / Python 3.12.14 完成，其他平台仍須在接收端驗證。

- [下載 2.2.14 分享包](dist/ipse-paper-research-2.2.14-share.zip) · [完整安裝指令](dist/2.2.14/INSTALL_AGENT_zh-TW.md) · [SHA-256 校驗檔](dist/2.2.14/ipse-paper-research-2.2.14.sha256)
- [API Key 申請與設定](docs/API_KEYS.md) · [技能操作規則](skill/SKILL.md) · [修正與驗證結果](reports/2026-12-12-v2.2.14-release.md)

## 功能

- 整合 16 個來源，提供各來源支援的關鍵字搜尋、單篇識別碼查詢與 DOI 批次。
- 13 個來源提供 PDF 下載路徑；實際成功取決於開放取用（OA）、文章授權、服務可用性與網路條件。
- 跨來源書目去重、保留來源與衝突證據，匯出 JSON、JSONL、CSV、BibTeX、RIS。
- 執行前能力盤點與 `--plan`；批次進度、中斷續跑、有限重試與服務等待期限。
- PDF 結構檢查、頁數、SHA-256、文章識別證據、版本類型與快取驗證。
- 安裝設定檢查、可重現的技能封裝及逐檔 manifest 校驗。

工具不提供付費牆繞過、訂閱權限或資料庫完整鏡像，也不自動判定論文科學品質。Google Scholar 路徑使用第三方 SerpAPI 或 `scholarly`，並非本工具取得了 Google 官方 Scholar API。

## 資料來源與有／無 API Key 的差別

下表描述 **2.2.14 實作能力**，不是遠端服務即時可用性的保證。Key 通常提供身分識別、配額或 API 使用資格；全文訂閱與文章授權是另一件事。

| 來源／`--source` | 不設定 API Key | 設定後的用途 | 本工具全文能力 |
|---|---|---|---|
| arXiv / `arxiv` | 公開 API 搜尋 | 無 Key 欄位 | 公開預印本 PDF |
| ACL Anthology / `acl` | 公開網站搜尋；預設為選定會議／年份範圍 | 無 Key 欄位 | 可取得的 Anthology PDF |
| Hugging Face Papers / `hf` | 論文搜尋／每日列表 | 無 Key 欄位 | 論文連結的 arXiv PDF |
| PubMed / `pubmed` | NCBI 公開 API | `NCBI_API_KEY` 提升允許額度；可填 `NCBI_EMAIL` | PMC／NLM Cloud 開放全文，非全部 PubMed 文獻 |
| Semantic Scholar / `s2` | 可選匿名模式，易受共享配額限制 | `S2_API_KEY` 使用核准金鑰，仍會限流 | OA PDF 連結及明確啟用的備援來源 |
| CORE / `core` | 程式可嘗試匿名 API，可能被拒絕或限流 | `CORE_API_KEY` 使用申請所得權限／配額 | 可取得的 OA PDF 連結 |
| Unpaywall / `unpaywall` | 無 Key，但須填 `UNPAYWALL_EMAIL`；僅 DOI | 不使用 API Key | DOI 的合法 OA 位置，也供其他模組備援 |
| Crossref / `crossref` | 公開書目搜尋／DOI | 可填 `CROSSREF_EMAIL` 作 polite 識別；未接入付費 Key | 書目與連結，拒絕 `--download` |
| OpenAlex / `openalex` | 基本匿名書目搜尋／DOI | `OPENALEX_API_KEY` 使用帳號額度 | 書目與連結，拒絕 `--download` |
| Elsevier / `elsevier` | 預設 API 模式不能執行；選用網頁模式另有條件 | `ELSEVIER_API_KEY` 是 API 前提，仍需來源核准／授權 | OA／授權文章；PDF 只給首頁時改取有授權的全文 XML（附可閱讀 HTML，不含圖片）；Key 不授予訂閱 |
| IEEE / `ieee` | 可嘗試公開網站端點，非正式無 Key API，可能失效 | `IEEE_API_KEY` 啟用官方搜尋 API | OA／授權 PDF |
| Springer Nature / `springer` | 預設搜尋回退 Crossref；DOI 亦用 Crossref | OA／Metadata Key 選擇對應 API；明確 `--oa`、`--meta` 須相應 Key | 可取得的文章 PDF |
| Wiley / `wiley` | Crossref 搜尋及可取得的 OA 路徑 | `WILEY_TDM_TOKEN` 用於 TDM 下載 | 仍受文章授權、機構網路限制 |
| Taylor & Francis / `tandf` | Crossref 搜尋及可取得的 PDF 路徑 | `TANDF_API_KEY` 用於 TDM 嘗試，須向出版社確認接入 | OA／授權內容，未保證 Token 端點可用 |
| Google Scholar / `gscholar` | `scholarly` 網頁查詢，可能遇驗證或封鎖 | `SERPAPI_KEY` 改走第三方 SerpAPI，額度依方案 | 可取得的公開 PDF 連結 |
| GitHub / `github` | 公開 repository 搜尋，匿名配額較低 | `GITHUB_TOKEN` 用於已驗證請求 | 程式庫與相關連結，不下載論文 PDF |

建議先建立空白設定，以 arXiv、PubMed、ACL、HF 及 Crossref／OpenAlex 探索；需要 DOI 全文再補上 Unpaywall Email，按需求申請其他 Key。匿名模式也須遵守限流，不用平行程序或換 Key 規避等待。

服務配額與核准條件以 [OpenAlex 官方認證說明](https://help.openalex.org/api/authentication/) 及 [Semantic Scholar 官方 API 頁](https://www.semanticscholar.org/product/api#api-key) 等來源為準；完整入口見 [API Key 文件](docs/API_KEYS.md)。

## 安裝方式一：交給 Agent

Agent 必須能執行 Python、讀寫檔案並連線 HTTPS，也可透過遠端主機或容器執行。只有聊天能力的 Agent 無法單靠 ZIP 執行技能。

1. 下載 [2.2.14 分享包](dist/ipse-paper-research-2.2.14-share.zip)，解壓到探索目錄以外的暫存位置。外層應只有同版指南、技能 ZIP、SHA-256 檔。
2. 依 [完整安裝指令](dist/2.2.14/INSTALL_AGENT_zh-TW.md) 校驗後再解壓技能 ZIP；內層根目錄為 `ipse-paper-research/`，含 82 個正式檔案及套件 manifest。
3. 確認 Agent 實際技能或工具目錄，盤點所有同名技能，只保留一個啟用版本。舊版備份移到所有探索根目錄以外。
4. 在技能目錄外建立 Python 3.11+ 環境，安裝技能的 `scripts/requirements.txt`；完整驗收再加 `scripts/requirements-test.txt`。先離線測試，再切換正式目錄。
5. 執行 `manage_skill.py init-config`，完成下節設定與安裝後檢查，再接入 Agent。

支援 `SKILL.md` 的 Agent 只註冊完整套件目錄一次。例如 Agent 的技能探索目錄為 `<skills-root>` 時，安裝到 `<skills-root>/ipse-paper-research/`；實際位置依各 Agent 的設定，本專案不限定特定 Agent。沒有技能探索器的 Agent，可註冊固定 Python 執行檔及 `scripts/paper_research.py` 為命令工具，並提供 [SKILL.md](skill/SKILL.md) 作使用規則。參數逐項傳遞，不把查詢拼接成 shell 程式碼。

可直接交給 Agent：

> 請依分享包的 INSTALL_AGENT_zh-TW.md 安裝 iPSE Paper Research 2.2.14。先校驗雜湊、盤點重複技能，在獨立 Python 環境測試，再保留唯一啟用入口。保留既有專用 .env，不讀取其他工具設定、不輸出 Key。回報安裝位置、設定路徑、依賴、離線測試與小量線上驗證結果。

技能 ZIP SHA-256：`0730a1dd00dc365ddc4accb9594dec94352827d800f03e5e0c8cc6fd66e0a999`。

外層分享 ZIP SHA-256：`d58db88771600b9f309d48c2d415c5a202ddc443837d9bb0db93c9e7bfacf0f9`。雜湊檢查傳輸完整性，不是數位簽章。升級、去重與失敗回復依完整指南處理，不直接覆蓋舊安裝。

## 安裝方式二：從 repository 執行 CLI

適合手動操作與開發；clone 不會自動註冊 Agent 技能。`skill/` 是工作原始碼，已有正式安裝時不要將它再次註冊。

### Windows PowerShell

先安裝 Python 3.11+ 與 Git；此範例用 Python Launcher 選 3.12，在專案的父目錄執行。既有 checkout 可略過 clone 與建立環境。

```powershell
git clone https://github.com/d9148408/iPSE_Paper_Research.git
Set-Location iPSE_Paper_Research
py -3.12 -m venv .venv
$ipsePython = (Resolve-Path '.venv\Scripts\python.exe').Path
$ipseSkill = (Resolve-Path 'skill').Path
$ipseOutput = Join-Path ([Environment]::GetFolderPath('UserProfile')) 'ipse-research-results'
& $ipsePython -m pip install -r requirements.txt
& $ipsePython -m pip check
& $ipsePython -B -X utf8 "$ipseSkill\scripts\manage_skill.py" init-config
& $ipsePython -B -X utf8 "$ipseSkill\scripts\manage_skill.py" doctor --check-runtime --check-config --capabilities
```

每步確認結束碼 0 再繼續。三個變數只存在當前工作階段，另開終端須重新設定。使用正式安裝時，將 `$ipseSkill` 指向唯一安裝位置，`$ipsePython` 指向其專用環境。

### macOS / Linux shell

確認 `python3 --version` 至少為 3.11；部分 Linux 發行版需先安裝 `python3-venv`。

```bash
git clone https://github.com/d9148408/iPSE_Paper_Research.git
cd iPSE_Paper_Research
python3 -m venv .venv
ipse_python="$PWD/.venv/bin/python"
ipse_skill="$PWD/skill"
ipse_output="$HOME/ipse-research-results"
"$ipse_python" -m pip install -r requirements.txt
"$ipse_python" -m pip check
"$ipse_python" -B -X utf8 "$ipse_skill/scripts/manage_skill.py" init-config
"$ipse_python" -B -X utf8 "$ipse_skill/scripts/manage_skill.py" doctor --check-runtime --check-config --capabilities
```

每步成功再繼續。正式技能 ZIP 內沒有根目錄 requirements 入口，請使用技能的 `scripts/requirements.txt`。預設 API 路徑不需瀏覽器；選用 `--scrapling` 前另讀來源文件，網頁模式不保證穩定。

## 設定 `.env`

依 **執行 Python 的使用者家目錄** 定位；遠端／容器使用該環境自己的家目錄。

| 作業系統 | 唯一設定檔 |
|---|---|
| Windows | `~/AppData/Local/ipse-paper-research/.env` |
| macOS | `~/Library/Application Support/ipse-paper-research/.env` |
| Linux | `~/.config/ipse-paper-research/.env` |

`init-config` 只在不存在時建立空白範本，不覆蓋舊檔。即使不使用 Key，也先建立設定。用文字編輯器以 UTF-8 填需要的欄位，其餘留白，保留所有欄位名稱；見 [空白範本](skill/references/env-template.env)。

程式只以這份檔案為準，不讀專案、技能內或其他工具的 `.env`，也不以繼承的同名環境變數覆寫設定。Key 不放進命令列、Agent 提示、Git、截圖或分享包。更新 Key 只需修改外部設定，無須重打包。

| 欄位 | 申請方式與官方入口 |
|---|---|
| `S2_API_KEY` | [Semantic Scholar](https://www.semanticscholar.org/product/api#api-key) 申請表說明用途與流量，取得核准 Key |
| `OPENALEX_API_KEY` | [OpenAlex](https://help.openalex.org/api/authentication/) 註冊並驗證 Email，在帳號設定取得 Key |
| `CORE_API_KEY` | [CORE API](https://core.ac.uk/services/api) 申請服務／方案與 Key |
| `NCBI_API_KEY`、`NCBI_EMAIL` | [NCBI API Key Management](https://support.nlm.nih.gov/knowledgebase/article/KA-05317/en-us)；Email 填自己信箱 |
| `UNPAYWALL_EMAIL`、`CROSSREF_EMAIL` | 不申請 Key，填有效聯絡 Email；見 [Unpaywall](https://unpaywall.org/products/api)、[Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/) |
| `ELSEVIER_API_KEY` | [Elsevier Developer Portal](https://dev.elsevier.com/) 註冊應用與 Key，另確認 API／機構授權 |
| `SPRINGER_OA_API_KEY`、`SPRINGER_META_API_KEY` | [Springer Nature](https://dev.springernature.com/docs/quick-start/authentication/) 註冊並確認對應產品／Key；`SPRINGER_API_KEY` 為舊 OA 別名 |
| `IEEE_API_KEY` | [IEEE Developer Portal](https://developer.ieee.org/) Register／Getting Started 申請 |
| `WILEY_TDM_TOKEN` | [Wiley TDM 指南](https://onlinelibrary.wiley.com/library-info/resources/text-and-datamining)，登入、確認協議並取得 Token |
| `TANDF_API_KEY` | 依 [T&F TDM 政策](https://taylorandfrancis.com/our-policies/textanddatamining/) 聯絡出版社，確認接入方式後設定 |
| `SERPAPI_KEY` | [SerpAPI Scholar 文件](https://serpapi.com/google-scholar-api) 註冊帳號，在 Dashboard 取得 Key，額度依方案 |
| `GITHUB_TOKEN` | [GitHub PAT](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)，公開搜尋只需最小讀取權限 |

詳細步驟、欄位優先順序與驗證方法見 [API_KEYS.md](docs/API_KEYS.md)。入口核對日期：2026-12-04；條件與配額以服務方公告為準。

## 使用範例

沿用 Windows 步驟的三個變數。macOS／Linux 將 `& $ipsePython` 改為 `"$ipse_python"`，腳本與輸出改用 `"$ipse_skill/..."`、`"$ipse_output"`。輸出放在技能與 repository 之外。

### 能力盤點與預檢

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" --capabilities
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" -q 'process optimization' --source crossref openalex --openalex-anonymous --plan
```

`--capabilities` 顯示模式、依賴及欄位設定狀態；`--plan` 檢查本機條件，不發出 HTTP 或寫搜尋輸出。通過不代表 Key 有效或文章可下載。

### 跨來源搜尋與匯出

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" -q 'process optimization' --source crossref openalex --openalex-anonymous -n 5 --output-dir $ipseOutput --export json jsonl csv bibtex ris
```

`-n` 為每個來源最多筆數，非去重後總數。這兩個來源只讀單頁，未提供完整游標遍歷；可能少於指定數量。去重保留來源與衝突，不強制合併識別碼互相衝突的文章。

### 無 Key 搜尋並嘗試全文

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" -q 'process optimization' --source arxiv pubmed -n 2 --download --output-dir $ipseOutput --export json bibtex ris
```

arXiv 為預印本，PubMed 全文依 PMC 開放內容而定。可加 `--version-policy published`、`accepted` 或 `preprint` 精確選版本；預設 `any` 也接受未知版本。

### S2 匿名與明確啟用備援

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" -q 'process optimization' --source s2 --s2-anonymous --s2-fallback-sources arxiv pubmed -n 2 --output-dir $ipseOutput --export json
```

匿名旗標忽略已填的 S2 Key，不改設定。預設至多三次嘗試、45 秒退避預算；過長 `Retry-After` 記為延後，不提前重試。備援成功標示實際來源並保留 S2 失敗證據，不能當作 S2／Key 可用證明。備援不接受 S2 專屬引用排序、領域及年份範圍，詳見 [S2 規則](skill/references/s2-api.md)。

### DOI 全文與清單

先填 `UNPAYWALL_EMAIL`：

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\unpaywall.py" --doi '10.1371/journal.pone.0000308' --download --output-dir $ipseOutput --export json ris
```

自行建立 `dois.txt`，每行一個 DOI，可留空行、`#` 註解；重複 DOI 會略過。將清單實際絕對路徑傳入：

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" --doi-list "$ipseOutput\dois.txt" --source unpaywall --download --output-dir $ipseOutput --export json bibtex ris
```

Crossref／OpenAlex 查到的 DOI 可交給 Unpaywall 等全文路徑；`crossref`、`openalex`、`github` 不接受 `--download`。PMID、arXiv ID 與來源專屬條件見 [來源文件](skill/references/databases.md) 及各腳本 `--help`。

### 中斷續跑

將 `batch-ID.json` 換成執行後實際產生的 batch manifest，勿自行建立假檔：

```powershell
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" --resume "$ipseOutput\batch-ID.json"
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" --resume "$ipseOutput\batch-ID.json" --retry-failed
```

一般續跑檢查完成 PDF 與未完成工作；`--retry-failed` 只重跑失敗項。服務等待期限仍有效。批次預設依序執行，每工作 300 秒，可用 `--job-timeout` 調整；超時終止程序樹並保存已有進度證據。

## 判讀輸出與驗證界線

- 書目匯出保留來源、識別碼、作者／年份、原始資料及衝突證據，不補造缺漏作者或文章。
- 每次查詢有獨立 run manifest，批次另保存子工作、狀態、錯誤與續跑資訊。
- PDF 保留原始位元組，sidecar 保存 SHA-256、頁數、結構與文章識別證據及版本。`identity_verified` 表示識別證據符合；`needs_review` 需人工查證，不能稱為已確認目標全文。

識別使用前兩頁 DOI／arXiv ID、題名、第一作者等證據，排除已辨識的參考文獻區並拒絕衝突出版識別碼。這不保證每節內容完整性；掃描影像、文字抽取不足與來源異常仍需人工檢視。

一般結束碼：`0` 完成（可合法查無資料）；`2` 參數、服務或書目格式錯誤；`3` 下載／批次未完整完成。非預期系統或檔案錯誤也可能回傳其他非零值。Crossref 混合清單有異常時保留可用項、列出 `metadata_errors` 並回傳非零，不能把部分結果報成完整成功。

## 安裝後驗證與疑難排解

```powershell
& $ipsePython -m pip check
& $ipsePython -B -X utf8 "$ipseSkill\scripts\manage_skill.py" doctor --check-runtime --check-config --capabilities
& $ipsePython -B -X utf8 "$ipseSkill\scripts\paper_research.py" -q 'chemical engineering' --source arxiv -n 1 --output-dir $ipseOutput --export json
```

先完成離線檢查，再做一筆線上搜尋；全文驗證再加 `--download` 並檢查 sidecar。`doctor` 的 configured 只表示已填設定，不是遠端認證結果。

| 情況 | 處理方式 |
|---|---|
| 找不到 `.env` | 用同一 Python／執行使用者跑 `init-config`，確認 `doctor` 顯示路徑 |
| 缺依賴或版本不符 | 在實際虛擬環境安裝 requirements，再跑 `pip check` |
| 401／403 | 核對來源、帳號核准、Key 及文章權限；僅狀態碼不能確定原因 |
| 429／RetryDeferred | 遵守等待、減少請求，或使用允許的其他來源，不無限重試 |
| OA PDF 可下載 | 只能證明該路徑可存取，不能證明 Wiley Token 或其他 Key 有效 |
| 有書目無 PDF | 檢查來源下載能力、OA 位置及版本政策；摘要不等於全文 |
| Windows 寫入失敗 | 關閉占用程式、確認目錄可寫；特定短暫占用有限重試，不自動修改權限／唯讀屬性 |
| 網頁模式遇驗證 | 改用官方 API／其他合法來源；網頁端點不保證持續可用 |

完整離線回歸，在 repository 根目錄執行：

```powershell
& $ipsePython -m pip install -r requirements-dev.txt
& $ipsePython -B -X utf8 -m unittest discover -s "$ipseSkill\tests" -v
```

正式安裝改用技能的 `scripts/requirements-test.txt`，並保有 runtime 依賴。本版原始碼與解壓版各 **702 項通過**，屬已記錄的 Windows 發行驗證，不代表每次 API 都成功，也不替代接收端驗收。見 [報告](reports/2026-12-12-v2.2.14-release.md) 及 [平台測試規則](skill/references/validation.md)。

## 專案結構與歷史

```text
skill/                  原始碼、SKILL.md、參考文件及回歸測試
docs/                   API 設定、開發流程與專案說明
reports/                去除私密資訊的修正／驗證報告
dist/                   已發行 ZIP、同版指南與校驗檔
requirements.txt        CLI runtime 依賴入口
requirements-dev.txt    完整回歸依賴入口
```

Git 納入 2.2.3 至 2.2.14 發行包，更早版本保留在維護端。原始稽核、runtime、搜尋結果、PDF、實際 `.env` 不上傳；正式回歸測試保留與上傳，一次性產物依可重建性清理。詳見 [專案結構](docs/PROJECT_LAYOUT.md)。

2.2.10 是 2.2.7 之後的第一個發行版，包含未單獨封裝的 2.2.8、2.2.9：修正三輪獨立審查發現的 PDF 身分判定、批次、設定、書目與各來源問題，將 Scrapling 升到 0.5.3，並讓 ACL Anthology 的 `--scrapling` 讀取網站目前的搜尋結果。回歸測試由 451 項增為 641 項；歷史 ZIP、指南與校驗檔皆保留原內容。

2.2.11 修正 2.2.10 深度審查確認的錯誤：非 JSON 回應與格式錯誤的連結只讓單篇失敗、Crossref 授權的開放取用判斷、PubMed 單篇格式錯誤不再整批失敗、ACL 與 Semantic Scholar 解析、設定重複鍵規則、DOI 清理、封裝可重現性，以及 Windows PowerShell 5.1 的離線驗收步驟。回歸測試增為 665 項。

2.2.12 新增 Elsevier 全文 XML 後備：訂閱文章的 API PDF 只給首頁時，以 `view=FULL` 取得有授權的全文 XML，核對 DOI 與本文後保存原始 XML、證據 sidecar 與不含圖片的可閱讀 HTML；沒有授權時 Elsevier 回 HTTP 400，文章維持無法取得。回歸測試增為 684 項。

2.2.13 新增 PMC 全文 XML 後備：PMC 只以 JATS XML 保存、沒有 PDF 的版本（例如 TDM 授權的 NIH 作者稿），在 PubMed 下載與各 DOI 來源共用的 OA 後備中，於所有 PDF 路線失敗後改取 XML，核對路徑、MD5、PMCID 與 DOI 後保存原始 XML、證據 sidecar 與不含圖片的可閱讀 HTML。回歸測試增為 702 項。

2.2.14 只更新技能文件：`SKILL.md` 記載 Scrapling 的 `solve_cloudflare` 選項及本工具的 `--scrapling` 路線未啟用它，程式行為與 2.2.13 相同。後續流程見 [DEVELOPMENT.md](docs/DEVELOPMENT.md)。

程式庫公開可讀，目前未附另行指定的軟體授權條款，不宣稱採用某一開源授權。第三方套件依各自授權，論文及 API 資料須遵守來源的使用與再散布條件。
