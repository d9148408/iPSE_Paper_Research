# API Key 申請、設定與驗證

適用 iPSE Paper Research 2.2.14；官方入口核對日期為 2026-12-04。這份文件解釋目前程式如何使用設定。供應商方案、核准與配額會變動，依各節官方連結為準，不保證免費無限使用。

## 先決定需要哪些設定

| 起始方式 | 適用範圍 |
|---|---|
| 空白設定，沒有任何 Key／Email | arXiv、ACL、HF、PubMed，以及 Crossref／OpenAlex 基本探索；S2 等匿名路徑視遠端負載而定 |
| 只加聯絡 Email | Unpaywall DOI OA 查詢與共享全文備援；NCBI／Crossref 聯絡識別 |
| 加入個別 API Key | 官方 API、帳號配額或核准服務；仍不等於取得所有文章全文權限 |

CORE、IEEE、Google Scholar 的無 Key 嘗試可能被拒絕、限流或遇驗證頁；不建議把它們當成無條件穩定的服務。Elsevier 預設 API 必須有 Key。完整來源矩陣見 [README](../README.md)。

## 唯一設定檔與編輯方式

先以實際要執行技能的 Python 呼叫 `scripts/manage_skill.py init-config`。程式只在設定不存在時建立空白範本；已有設定不會被覆蓋。

| OS | 依執行使用者家目錄定位的路徑 |
|---|---|
| Windows | `~/AppData/Local/ipse-paper-research/.env` |
| macOS | `~/Library/Application Support/ipse-paper-research/.env` |
| Linux | `~/.config/ipse-paper-research/.env` |

即使沒有 Key 也須有這份設定檔。以 UTF-8 純文字編輯，保留 [範本](../skill/references/env-template.env) 的 16 個欄位，每行 `名稱=值`；不使用的值留白。取得 Key 後只將值貼到對應等號右側，不把整段 JSON、HTTP header、`Bearer ` 前綴或引號內的說明文字貼進去。Email 填自己的有效聯絡信箱，不沿用文件範例信箱。

本工具不使用專案 `.env`、技能內 `.env` 或其他工具設定，也不使用繼承環境變數作 Key 備援。遠端／容器必須在真正執行 Python 的環境建立設定，並持續保存該目錄。不要將真實設定放入 repository、壓縮檔或對話內容。

編輯完成執行 `scripts/manage_skill.py doctor --check-runtime --check-config --capabilities`；檢查結果只顯示 configured／blank 等狀態，不顯示值。這是本機檢查，不是金鑰有效性測試。

## 不需申請 Key 的來源與 Email

arXiv、ACL Anthology、HF Papers 沒有本工具對應的 Key 欄位；HF Papers 不需要模型下載用的 Hugging Face Token。

**Unpaywall：**將自己的有效 Email 填入 `UNPAYWALL_EMAIL`，不需建立 API Key。本模組只做 DOI 查詢，並將 OA 位置交給下載器；其他 DOI 全文備援也使用此欄位。官方要求請求帶聯絡 Email，見 [Unpaywall REST API](https://unpaywall.org/api)。

**Crossref：**公開 REST API 不需註冊 Key，可在 `CROSSREF_EMAIL` 填聯絡 Email 作 polite 識別。本版未填時依序使用 `NCBI_EMAIL`、`UNPAYWALL_EMAIL`；三者皆空時仍可走公開存取。本工具沒有 Metadata Plus 憑證欄位，不要把付費 Token 填成 Email。見 [Crossref 存取與認證](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/)。

## Semantic Scholar：`S2_API_KEY`

1. 開啟 [官方 API 頁](https://www.semanticscholar.org/product/api#api-key)，選擇 Request an API Key。
2. 依表單說明研究／應用用途、預計使用端點及流量，提供能收信的聯絡地址。
3. 等待官方核准與金鑰通知，再填入 `S2_API_KEY`。送出申請本身不表示已取得資格。

多數端點允許匿名，但所有匿名使用者共享限流，且高負載時可能進一步節流；部分端點要求 Key。參見 [官方 API 說明](https://webflow.semanticscholar.org/product/api) 與 [API 規格](https://api.semanticscholar.org/api-docs)。

本模組可用 `s2_search.py --anonymous`，批次用 `--s2-anonymous`，均不改設定。403 不能單憑狀態碼判定是撤銷、權限或其他原因；程序可能在總嘗試限制內轉匿名。因此命令成功也要看實際認證／來源證據，不能把匿名成功或 `fallback_success` 當成 Key 通過。見 [S2 執行規則](../skill/references/s2-api.md)。

## OpenAlex：`OPENALEX_API_KEY`

在 [OpenAlex](https://openalex.org/) 建立帳號並驗證 Email，依 [官方認證指引](https://help.openalex.org/api/authentication/) 在帳號 Settings 取得 API Key，填入 `OPENALEX_API_KEY`。基本匿名讀取與有 Key 額度不同；帳號額度與需認證的功能以官方最新說明為準。

本版只做單頁搜尋與 DOI metadata，不實作游標深度遍歷或 OpenAlex 全文下載。單一模組 `--anonymous`、批次 `--openalex-anonymous` 可忽略已填 Key；不會替使用者自動註冊。

## CORE：`CORE_API_KEY`

從 [CORE API 服務頁](https://core.ac.uk/services/api) 進入申請／註冊流程，依目前方案提交用途、流量及聯絡資料，取得服務方發給的 Key 後填入 `CORE_API_KEY`。API 介面見 [CORE v3 文件](https://api.core.ac.uk/docs/v3)。

程式在欄位空白時會嘗試匿名請求；這是程式行為，不表示 CORE 承諾匿名 API 一定可用。請以申請頁、帳號配額和實際回應確認服務資格，勿沿用舊版 API 註冊說明中的過時額度。

## NCBI / PubMed：`NCBI_API_KEY`、`NCBI_EMAIL`

登入 NCBI 帳號，點使用者名稱進入 Account Settings，在 API Key Management 建立 Key。貼到 `NCBI_API_KEY`，另在 `NCBI_EMAIL` 填自己的聯絡 Email。官方步驟見 [NLM：How do I get an API key?](https://support.nlm.nih.gov/knowledgebase/article/KA-05317/en-us)。

無 Key 可使用基本 E-utilities；Key 提升允許請求額度，仍須遵守 [NCBI 使用規則](https://www.ncbi.nlm.nih.gov/books/NBK25497/)。PubMed 是書目／摘要資料庫；Key 不會把沒有開放全文的文章變成可下載。

## Elsevier：`ELSEVIER_API_KEY`

登入 [Elsevier Developer Portal](https://dev.elsevier.com/)，按網站申請入口登記應用與研究用途，取得 Key 後填入 `ELSEVIER_API_KEY`。另確認需要的搜尋／全文 API 已核准，並向圖書館核對機構訂閱與適用網路；參見 [認證說明](https://dev.elsevier.com/tecdoc_api_authentication.html) 與 [Key 設定](https://dev.elsevier.com/api_key_settings.html)。

Key 是應用身分識別，不自動授予資料或產品存取權。若服務要求額外 institutional token 或不同接入流程，須先確認本模組是否支援；2.2.14 沒有另設此類 Token 欄位。Elsevier 依請求端（例如機構網路位址）判斷訂閱：PDF 只回首頁時，2.2.12 起會改取全文 XML，只有 Elsevier 對該請求端提供完整本文時才保存。不要將其他憑證硬塞進 `ELSEVIER_API_KEY`。

## Springer Nature：兩個產品的 Key

在 [Springer Nature Developer Portal](https://dev.springernature.com/docs/quick-start/authentication/) 註冊／登入，於 API Management 確認所需產品及 API Key：

- OA 產品的 Key 填 `SPRINGER_OA_API_KEY`。
- Metadata 產品的 Key 填 `SPRINGER_META_API_KEY`。
- `SPRINGER_API_KEY` 是舊 OA 別名，新設定優先用明確欄位；`SPRINGER_OA_API_KEY` 非空時優先於舊別名。

預設關鍵字搜尋優先 OA Key，其次 Metadata Key，均未填則用 Crossref。明確指定 `--oa` 或 `--meta` 時必須有對應 Key，不靜默換模式。DOI 查詢使用 Crossref；書目查詢資格不等於訂閱全文下載權。

## IEEE：`IEEE_API_KEY`

前往 [IEEE Developer Portal](https://developer.ieee.org/)，由 Register 與 Getting Started 完成註冊／申請，取得 Key 後填入 `IEEE_API_KEY`。全文 API 的商務／授權接入須另向 IEEE 確認，官方首頁亦將全文存取列為獨立事項。

有 Key 時程式使用官方搜尋 API；無 Key 的公開網站搜尋端點不是官方匿名 API 保障。單篇 DOI／PDF 的流程仍須看文章 OA 與授權，不能僅以 Key 欄位已填推定成功。

## Wiley：`WILEY_TDM_TOKEN`

依 [Wiley 官方 TDM 指南](https://onlinelibrary.wiley.com/library-info/resources/text-and-datamining) 登入 Wiley 帳號，在官方連結的 [Token 頁](https://static.wiley.com/tdm/) 確認適用協議並取得 Token。填入 `WILEY_TDM_TOKEN`；若撤銷／重新產生，換掉外部設定中的舊值。

訂閱文章仍需相應內容權限及機構網路條件。此工具以 Crossref 探索書目，下載時才使用 Token。OA 或某些端點即使未正確認證也可能回傳檔案，故下載成功不能單獨證明 Token 有效；應同時核對帳號發行／撤銷紀錄與認證回應。本文件提供安裝說明，不宣稱已替安裝者驗證其 Token。

## Taylor & Francis：`TANDF_API_KEY`

[官方 TDM 政策](https://taylorandfrancis.com/our-policies/textanddatamining/) 要求依適用協議使用內容，並建議聯絡出版社取得接入支援。使用官方頁面提供的聯絡方式，說明機構、研究用途、範圍與預計流量，確認核准的端點及憑證類型。

目前沒有從該官方指南確認到一個保證人人可自助領取本模組相容 Token 的流程。2.2.14 的 `TANDF_API_KEY` 會供其 TDM 下載路徑嘗試使用；只有出版社確認相容時再填入。若取得的介面不同，應視為需調整整合，而非不停嘗試 Token。無 Key 書目搜尋使用 Crossref。

## SerpAPI / Google Scholar：`SERPAPI_KEY`

從 [SerpAPI Google Scholar 文件](https://serpapi.com/google-scholar-api) 註冊帳號，登入 Dashboard 複製自己的 API Key，填入 `SERPAPI_KEY`。SerpAPI 是第三方服務，其免費試用／付費配額依 [當前方案](https://serpapi.com/pricing) 而定。

有 Key 時此模組走 SerpAPI；空白時走 `scholarly` 網頁方式，可能遇限流或驗證。SerpAPI 的查詢成功不等於取得 PDF 授權，也不能稱為 Google 官方提供免費 Scholar API。

## GitHub：`GITHUB_TOKEN`

登入 GitHub，依 Settings → Developer settings → Personal access tokens → Fine-grained tokens 建立 Token，設定有效期限及最小必要權限。公開 repository 搜尋不要授予寫入、管理或不相關私人 repository 權限。將值存入 `GITHUB_TOKEN`，見 [官方 PAT 指南](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)。

這個欄位只供本技能的 repository 搜尋使用，與安裝此公開工具不相干。下載／clone 公開專案不必先設定它。Token 可以提高認證請求配額，但仍有搜尋專屬限制，見 [REST API 限流](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)。

## 如何驗證而不誤判

1. `doctor` 確認唯一設定路徑、語法、欄位與依賴；不要輸出真實值。
2. 對需要的來源做一筆小量搜尋；明確記錄用 Key、匿名或備援，檢查實際來源與錯誤。先做書目再測 PDF，方便區分問題。
3. 全文測試記錄 DOI、下載來源、SHA-256、頁數與 sidecar 身分狀態。訂閱文獻需以合法授權環境測試。
4. 401／403 核對帳號與權限；429 遵守 Retry-After。不得以匿名或其他來源成功，推論原 Key 可用。

若發現 Key 外洩，在供應商帳號撤銷並更換外部設定；不要只刪掉工作目錄文字而留下 Git 歷史。正式分享包只含全空值範本，各安裝者自行建立設定。
