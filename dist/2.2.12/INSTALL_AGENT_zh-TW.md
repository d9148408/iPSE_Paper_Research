# iPSE Paper Research 2.2.12：交給目標電腦 Agent 的安裝指令

文件日期：2026-12-12。本版新增 Elsevier 全文 XML 後備：API 的 PDF 只給首頁時，改取有授權的全文 XML 並產生可閱讀 HTML。請將本文件、`ipse-paper-research-2.2.12.zip`、`ipse-paper-research-2.2.12.sha256` 一起交給目標電腦的 agent。以下是要實際執行的任務，不只是安裝建議。

本技能由 **逢甲大學化工系 智慧程序系統工程實驗室（莊曜禎老師）** 開發。

## 1. 任務、完成條件與範圍

請在本機安裝 iPSE Paper Research 2.2.12，依序完成套件校驗、重複版本盤點、隔離 Python 環境、離線測試、正式安裝、私密設定、線上功能驗證，最後交付安裝紀錄。

- 本套件採通用 Agent 安裝方式：先確認目標 agent 的技能／工具載入設定，再選定唯一正式安裝目錄。不要假設固定產品路徑，也不要為每個專案複製一套。
- 盤點所有會影響這個 agent 的技能來源。按 `SKILL.md` 的 `name: ipse-paper-research` 辨識，不能只看資料夾名稱；改成 `ipse-paper-research-old` 仍可能被探索到。
- 舊版本可以保留回復備份，但必須移出所有技能探索目錄。完成時只能有一個可被目前 agent 探索、啟用的版本。
- 保留既有專用 `.env`，不得用範本覆蓋。不要讀取或沿用其他工具目錄的 `.env`。不要把真實金鑰放進技能、安裝包、對話輸出或驗證報告。
- 所有 Python 環境、暫存資料、備份、測試輸出都放在技能目錄之外。不要修改其他技能或共用 Python 環境。
- 先在暫存位置驗證新版，再處理舊版及切換正式目錄。失敗時保留原版本及設定，不得報告安裝完成。
- 本機既有安裝若已符合唯一位置與專用設定規則，可維持原路徑；通用安裝文件不要求把它搬到另一個產品的預設目錄。

### 先選擇適合目標 Agent 的接入方式

| 目標 Agent 能力 | 安裝與接入方式 |
|---|---|
| 原生支援 `SKILL.md` | 使用它實際設定的技能根目錄；將完整套件放入 `ipse-paper-research` 子目錄，僅載入一次。 |
| 能執行命令／註冊工具，但沒有技能探索器 | 選定可持續保存的工具根目錄，安裝完整套件；註冊 Python CLI 作為工具，並提供 `SKILL.md` 作為使用說明。 |
| 透過遠端主機或容器執行工具 | 在真正執行 Python 的環境內安裝套件及依賴；`.env` 依該環境的 OS 與執行使用者家目錄定位，輸出與設定需持續保存。 |
| 目前沒有檔案／命令執行能力 | 先接入可執行 Python、讀寫檔案及連線 HTTPS 的執行環境，再按本文件安裝；單純附上 ZIP 不會產生執行能力。 |

這些是執行能力條件，與 Agent 品牌無關。沒有原生技能載入器時，可用下列命令形式接入；將每個參數分別傳遞，不要把查詢字串拼接成 shell 指令：

```text
執行檔：<本機專用 Python 的絕對路徑>
固定參數：-X utf8 <唯一安裝目錄>/scripts/paper_research.py
查詢參數範例：-q "process optimization" --source arxiv pubmed -n 1 --output-dir <輸出目錄>
使用說明來源：<唯一安裝目錄>/SKILL.md
```

其他供應商的專屬操作可依 `SKILL.md` 呼叫同一套件內的腳本。若 agent 不認識 `agents/` 內的介面中繼資料，可忽略這些選用檔案，無須更動套件。自動探索、工具註冊與重新載入方式依接收端設定，不能假定某個產品的特殊呼叫語法。

## 2. 發行包識別與預期雜湊

| 項目 | 固定值 |
|---|---|
| 版本 | `2.2.12` |
| ZIP | `ipse-paper-research-2.2.12.zip` |
| ZIP 大小 | `440210` bytes |
| ZIP SHA-256 | `46c8241f0c38971ec2fe2bb52f25e48a2eeb2657bb22ba5afe1cbfdc40fa2069` |
| 套件內容 | 79 個技能檔案，加 1 個 `package-manifest.json` |
| 離線驗收條件 | 共 684 tests；Windows 零 skips，macOS/Linux 僅允許第 6 節指定的一項平台 skip；所有平台均不得有 failures/errors |

以上雜湊只適用這一份 ZIP。收到分享壓縮檔時，先解壓至交付暫存目錄，確認僅有本文件、技能 ZIP 與 SHA-256 檔，再開始下列校驗；不要把外層分享 ZIP 當成技能包。若檔名相同但雜湊不同，停止，不要修改預期值來配合收到的檔案。外部 SHA-256 可比對傳輸完整性；套件內 manifest 可逐檔檢查，兩者都不是發行者數位簽章。

## 3. Windows：設定本機變數與確認 Python

以下 PowerShell 區塊適用 Windows PowerShell 5.1 與 PowerShell 7，按順序在**同一個工作階段**執行。若 agent 的每次 shell 呼叫都是新程序，請將區塊保存為本機腳本分階段執行，或重新載入相同變數；不要以不同預設目錄繼續。

先自行尋找本機 Python。優先 Python 3.12；支援下限為 3.11。可用 `Get-Command python,python3,py -ErrorAction SilentlyContinue`、`py -0p`（有 launcher 時）定位。不要沿用提供者電腦上的 Python 絕對路徑。若尚未安裝 Python，先完成本機 Python 3.12 安裝，再繼續。

下面的 `$ipseTransferDir`、`$ipseBasePython`、`$ipseAgentRoot` 需由 agent 根據本機實際位置填入，全部必須是真實絕對路徑。`$ipseAgentRoot` 是已確認的技能／工具根目錄，正式套件會放在其 `ipse-paper-research` 子目錄。沒有原生技能機制時，選定一個獨立、可持續保存的工具根目錄，並在第 9.1 節註冊入口。不要把範例字串原樣執行。

```powershell
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'

$ipseTransferDir = '<本機存放三個交付檔案的絕對路徑>'
$ipseBasePython = '<本機 Python 3.12 python.exe 的絕對路徑>'
$ipseAgentRoot = '<目標 Agent 已確認的技能或工具根目錄絕對路徑>'
if ($ipseAgentRoot -notmatch '^(?:[A-Za-z]:[\\/]|\\\\)') { throw 'Agent root must be an absolute Windows path' }
$ipseAgentRoot = [IO.Path]::GetFullPath($ipseAgentRoot)

if (-not (Test-Path -LiteralPath $ipseBasePython -PathType Leaf)) { throw 'Python executable not found' }
& $ipseBasePython -c "import sys; print(sys.version); sys.exit(0 if sys.version_info >= (3,11) else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required' }
$ipseUserHome = (& $ipseBasePython -c "from pathlib import Path; print(Path.home())").Trim()
$ipseStamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
$ipseZip = Join-Path $ipseTransferDir 'ipse-paper-research-2.2.12.zip'
$ipseHashFile = Join-Path $ipseTransferDir 'ipse-paper-research-2.2.12.sha256'
$ipseExpectedHash = '46c8241f0c38971ec2fe2bb52f25e48a2eeb2657bb22ba5afe1cbfdc40fa2069'
$ipseInstallPath = Join-Path $ipseAgentRoot 'ipse-paper-research'
$ipseState = Join-Path $ipseUserHome 'AppData\Local\ipse-paper-research'
$ipseEnv = Join-Path $ipseState '.env'
$ipseStage = Join-Path $ipseState ('installer\' + $ipseStamp)
$ipseBackup = Join-Path $ipseState ('backups\' + $ipseStamp)
$ipseRuntime = Join-Path $ipseState ('runtimes\2.2.12-' + $ipseStamp)
$ipseEvidence = Join-Path $ipseState ('verification\' + $ipseStamp)
$ipsePython = Join-Path $ipseRuntime 'Scripts\python.exe'

# 本階段只記錄既有設定的雜湊，不輸出內容。
$ipseEnvExisted = Test-Path -LiteralPath $ipseEnv -PathType Leaf
$ipseEnvBefore = if ($ipseEnvExisted) { (Get-FileHash -LiteralPath $ipseEnv -Algorithm SHA256).Hash } else { $null }
```

## 4. 先校驗 ZIP，再解壓與逐檔檢查

```powershell
if (-not (Test-Path -LiteralPath $ipseZip -PathType Leaf)) { throw 'ZIP not found' }
$ipseActualHash = (Get-FileHash -LiteralPath $ipseZip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($ipseActualHash -ne $ipseExpectedHash) { throw 'ZIP SHA-256 mismatch' }
if ((Get-Item -LiteralPath $ipseZip).Length -ne 440210) { throw 'ZIP byte size mismatch' }
$ipseSidecarHash = ((Get-Content -LiteralPath $ipseHashFile -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
if ($ipseSidecarHash -ne $ipseExpectedHash) { throw 'Checksum file does not match this release' }
$ipseChecksumLines = @(Get-Content -LiteralPath $ipseHashFile | Where-Object { $_.Trim() })
if ($ipseChecksumLines.Count -ne 2) { throw 'Expected exactly two checksum entries' }
$ipseGuideEntry = $ipseChecksumLines[1].Trim() -split '\s+',2
if ($ipseGuideEntry.Count -ne 2 -or $ipseGuideEntry[1] -ne 'INSTALL_AGENT_zh-TW.md') { throw 'Unexpected guide checksum entry' }
$ipseGuide = Join-Path $ipseTransferDir 'INSTALL_AGENT_zh-TW.md'
if ((Get-FileHash -LiteralPath $ipseGuide -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ipseGuideEntry[0]) { throw 'Installation guide SHA-256 mismatch' }

New-Item -ItemType Directory -Path $ipseStage,$ipseEvidence -Force | Out-Null
Expand-Archive -LiteralPath $ipseZip -DestinationPath $ipseStage
$ipseStagedSkill = Join-Path $ipseStage 'ipse-paper-research'
& $ipseBasePython -X utf8 (Join-Path $ipseStagedSkill 'scripts\manage_skill.py') verify $ipseZip
if ($LASTEXITCODE -ne 0) { throw 'Package inventory/hash verification failed' }
```

預期回傳版本 `2.2.12`、`files: 79`、相同 ZIP SHA-256。此時暫存副本不在技能探索目錄，因此不算第二套啟用技能。不得把暫存目錄加進 agent 的技能搜尋路徑。

## 5. 盤點重複版本，建立明確的退役清單

先盤點已選定的 `$ipseAgentRoot`，再從接收端設定及註冊清單補齊所有可能提供同名技能／工具的位置。以下清單不能用任一產品的預設路徑代替實際盤點：

1. 目標 agent 實際啟用的使用者、專案、團隊與自訂技能／工具根目錄。
2. 其他本機已設定的技能搜尋根目錄，以及 agent 技能清單中顯示的同名來源。
3. 若有管理員／系統／插件提供的同名技能，應使用該來源的正式管理方式停用重複項，不能直接改寫插件快取或共用系統檔。無權處理時，將單一版本驗收列為阻塞。

只有資料夾改名、把 `.bak` 放在 `skills` 內，或建立第二個指向同一套的探索連結，都不符合本文件的單一版本要求。跨多個專案時，最終紀錄應列出實際盤點的專案範圍，不得聲稱已掃描未知的所有 repository。

```powershell
# 額外可管理的專案技能根目錄，以及已啟用但需另行管理的來源分開列出。
$ipseExtraSkillRoots = @()
$ipseReadOnlySkillRoots = @()
$ipseDiscoveryRoots = @($ipseAgentRoot)
$ipseDiscoveryRoots += $ipseExtraSkillRoots
$ipseDiscoveryRoots = @($ipseDiscoveryRoots | ForEach-Object { [IO.Path]::GetFullPath($_) } | Sort-Object -Unique)
$ipseManagedRoots = @($ipseDiscoveryRoots)
$ipseDiscoveryRoots = @(($ipseDiscoveryRoots + $ipseReadOnlySkillRoots) | ForEach-Object { [IO.Path]::GetFullPath($_) } | Sort-Object -Unique)

function Find-IpseSkill {
    param([string[]]$Roots)
    foreach ($root in $Roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        Get-ChildItem -LiteralPath $root -Filter SKILL.md -File -Recurse -Force | ForEach-Object {
            $raw = Get-Content -LiteralPath $_.FullName -Raw -Encoding utf8
            $front = [regex]::Match($raw, '(?s)\A---\s*\r?\n(.*?)\r?\n---(?:\r?\n|$)').Groups[1].Value
            if ($front -match '(?m)^name:\s*["'']?ipse-paper-research["'']?\s*(?:#.*)?$') {
                $_.Directory.FullName
            }
        }
    }
}
$ipseOldPaths = @(Find-IpseSkill -Roots $ipseDiscoveryRoots | Sort-Object -Unique)
$ipseOldPaths | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ipseEvidence 'previous-skills.json') -Encoding utf8
$ipseOldPaths
```

這段檔案掃描是基本盤點；必須另外檢查指向技能的 symlink/junction，以及 agent 實際顯示的技能來源。不要對未知連結目標執行遞迴移動。若管理員／插件提供者已透過正式機制停用，請記錄證據後從「有效探索來源」移除；不能只減少掃描範圍掩蓋仍啟用的副本。若唯一正式目錄已存在，但不在同名技能清單內，先查明內容，不能直接覆蓋。

## 6. 建立專用 Python 環境並在暫存版驗證

先由接收端 agent 將下列 Python 區塊原樣儲存為技能目錄外的驗收器：Windows 使用 `$ipseEvidence/accept_offline_tests.py`；macOS/Linux 使用自己選定的 `<evidence>/accept_offline_tests.py`。這是安裝流程的本機輔助檔，不要加入技能套件或探索路徑。

驗收器使用 `unittest` 的結構化結果，檢查總數、完整測試 ID 與跳過原因，正常執行時從 `sys.platform` 取得實際平台，沒有切換平台的參數：

- Windows：全部 684 項測試執行，零 failures/errors/skips。
- macOS/Linux：同樣發現 684 項測試，且必須只跳過 `test_release_220.Release220.test_failed_job_assignment_cannot_start_provider`，原因必須恰為 `Windows Job Object gate`。其餘適用測試均須通過。這項跳過不證明 Windows Job Object 行為已在該平台驗證。
- 任何依賴不足、其他測試 ID、其他原因、多餘/重複 skip、測試總數不符、failure/error 或預期失敗都拒絕。補齊依賴只能處理依賴缺漏，不能消除正確的 Windows-only 平台 skip。

```python
"""Run the released suite and enforce the exact receiving-platform contract."""
import argparse
import json
from pathlib import Path
import sys
import unittest

PLATFORM_SKIP = {
    'test': 'test_release_220.Release220.test_failed_job_assignment_cannot_start_provider',
    'reason': 'Windows Job Object gate',
}


def acceptance(report):
    platform = report['platform']
    reasons = []
    if platform not in {'win32', 'darwin', 'linux'}:
        reasons.append('unsupported_platform')
    if report['tests_run'] != report['expected_tests']:
        reasons.append('test_count_mismatch')
    for field in ('failures', 'errors', 'expected_failures', 'unexpected_successes'):
        if report[field]:
            reasons.append(field)
    expected_skips = [PLATFORM_SKIP] if platform in {'darwin', 'linux'} else []
    if report['skipped'] != expected_skips:
        reasons.append('unexpected_skip_inventory')
    return reasons


def self_test():
    def fixture(platform, skipped=(), **changes):
        return dict(platform=platform, tests_run=10, expected_tests=10,
                    failures=[], errors=[], expected_failures=[], unexpected_successes=[],
                    skipped=list(skipped), **changes)
    cases = [
        ('windows_all_pass', fixture('win32'), True),
        ('linux_known_platform_skip', fixture('linux', [PLATFORM_SKIP]), True),
        ('macos_known_platform_skip', fixture('darwin', [PLATFORM_SKIP]), True),
        ('windows_platform_skip_rejected', fixture('win32', [PLATFORM_SKIP]), False),
        ('linux_missing_expected_gate_rejected', fixture('linux'), False),
        ('linux_extra_dependency_skip_rejected', fixture('linux', [PLATFORM_SKIP, {'test':'fixture.Dependency', 'reason':'Install requirements-test.txt'}]), False),
        ('macos_dependency_skip_rejected', fixture('darwin', [{'test':'fixture.Dependency', 'reason':'Install requirements-test.txt'}]), False),
        ('windows_dependency_skip_rejected', fixture('win32', [{'test':'fixture.Dependency', 'reason':'Install requirements-test.txt'}]), False),
        ('wrong_reason_rejected', fixture('linux', [{**PLATFORM_SKIP, 'reason':'missing dependency'}]), False),
        ('wrong_test_id_rejected', fixture('linux', [{**PLATFORM_SKIP, 'test':'fixture.Other'}]), False),
        ('duplicate_platform_skip_rejected', fixture('linux', [PLATFORM_SKIP, PLATFORM_SKIP]), False),
        ('unsupported_platform_rejected', fixture('other'), False),
    ]
    for field, value in [('tests_run', 9), ('failures', ['fixture.Failure']),
                         ('errors', ['fixture.ImportError']), ('expected_failures', ['fixture.XFail']),
                         ('unexpected_successes', ['fixture.XPass'])]:
        report = fixture('win32')
        report[field] = value
        cases.append((field+'_rejected', report, False))
    results = []
    for name, report, expected in cases:
        reasons = acceptance(report)
        results.append(dict(case=name, expected_accepted=expected, accepted=not reasons,
                            passed=(not reasons)==expected, rejection_reasons=reasons))
    print(json.dumps({'kind':'synthetic_acceptance_self_test', 'native_platform_tested':False,
                      'cases':results}, indent=2))
    return 0 if all(row['passed'] for row in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--tests', type=Path)
    parser.add_argument('--expected-tests', type=int)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.tests or not args.report or not args.expected_tests or args.expected_tests < 1:
        parser.error('--tests, positive --expected-tests, and --report are required')
    suite = unittest.defaultTestLoader.discover(str(args.tests.resolve()))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = dict(platform=sys.platform, tests_run=result.testsRun,
                  expected_tests=args.expected_tests,
                  failures=[test.id() for test, _ in result.failures],
                  errors=[test.id() for test, _ in result.errors],
                  expected_failures=[test.id() for test, _ in result.expectedFailures],
                  unexpected_successes=[test.id() for test in result.unexpectedSuccesses],
                  skipped=[dict(test=test.id(), reason=reason) for test, reason in result.skipped])
    report['rejection_reasons'] = acceptance(report)
    report['accepted'] = not report['rejection_reasons']
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0 if report['accepted'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
```

```powershell
& $ipseBasePython -m venv $ipseRuntime
if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed' }

$ipseIsPython312 = (& $ipsePython -c "import sys; print(sys.version_info[:2] == (3,12))").Trim() -eq 'True'
if ($ipseIsPython312) {
    # Windows / Python 3.12：重現完整測試環境，包含測試相依套件。
    & $ipsePython -m pip install -r (Join-Path $ipseStagedSkill 'scripts\requirements-lock.txt')
} else {
    # 其他支援的 Python 版本：使用直接依賴與測試依賴，不硬套 Windows 3.12 lock。
    & $ipsePython -m pip install -r (Join-Path $ipseStagedSkill 'scripts\requirements.txt') -r (Join-Path $ipseStagedSkill 'scripts\requirements-test.txt')
}
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& $ipsePython -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency conflicts detected' }

$ipseTestRunner = Join-Path $ipseEvidence 'accept_offline_tests.py'
if (-not (Test-Path -LiteralPath $ipseTestRunner -PathType Leaf)) { throw 'Save the Python acceptance runner above before continuing' }
# Windows PowerShell 5.1 turns redirected native stderr into errors, which 'Stop' makes fatal
# even when every test passes; unittest writes its progress to stderr. Run these two commands
# with 'Continue', judge them by exit code, and save the output as UTF-8 text.
function Invoke-IpseLogged {
    param([string]$LogPath, [string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $ipsePython @Arguments 2>&1 | ForEach-Object { "$_" } | Set-Content -LiteralPath $LogPath -Encoding UTF8
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
}
$ipseExit = Invoke-IpseLogged -LogPath (Join-Path $ipseEvidence 'acceptance-self-test.json') -Arguments @('-X', 'utf8', $ipseTestRunner, '--self-test')
if ($ipseExit -ne 0) { throw 'Acceptance runner self-test failed' }
$ipseExit = Invoke-IpseLogged -LogPath (Join-Path $ipseEvidence 'offline-tests.log') -Arguments @('-X', 'utf8', $ipseTestRunner, '--tests', (Join-Path $ipseStagedSkill 'tests'), '--expected-tests', '684', '--report', (Join-Path $ipseEvidence 'offline-acceptance.json'))
if ($ipseExit -ne 0) { throw 'Offline acceptance failed; inspect offline-acceptance.json and offline-tests.log' }
```

核心直接相依版本：`requests 2.33.1`、`beautifulsoup4 4.15.0`、`arxiv 4.0.0`、`scholarly 1.7.11`、`PyGithub 2.9.1`、`pypdf 6.21.4`，以及 scholarly 需要的 `bibtexparser 1.4.4`。以套件中的 requirements 為準，不使用 `pip install --upgrade` 改成任意新版本。

完整離線驗收需要測試依賴；只有核心依賴時，舊版 HTML／Scrapling fixture 套件可能被跳過，驗收器會拒絕。這與 macOS/Linux 唯一允許的 Windows Job Object 平台 skip 不同；依賴 skip 必須補齊依賴後重跑。離線測試不需下載瀏覽器；只有日後明確使用實際 Scrapling 瀏覽器模式時，才依套件說明安裝其瀏覽器資源。本版使用 Scrapling 0.5.3，瀏覽器資源由 `scrapling install` 下載（Patchright 的 Chromium，約 720 MB）；先前在 Scrapling 0.4 環境執行過 `scrapling install` 的，升級後要改用 `scrapling install --force`，否則舊的完成標記會略過新版下載。

## 7. 退役舊版並安裝唯一正式版本

先確認上一節全部通過，且已列完同名來源。以下範例只自動處理已盤點、非連結、位於具體使用者技能根目錄內的目錄。管理員／插件與 symlink 情況先完成其專屬處理，不得拿這段當作通用刪除工具。

```powershell
function Assert-IpseChildPath {
    param([string]$Path, [string[]]$Parents)
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\','/')
    $inside = $false
    foreach ($parent in $Parents) {
        $prefix = [IO.Path]::GetFullPath($parent).TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
        if ($full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { $inside = $true }
    }
    if (-not $inside) { throw "Path outside inventoried skill roots: $full" }
}
foreach ($root in $ipseDiscoveryRoots) {
    $prefix = $root.TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
    foreach ($outside in @($ipseState,$ipseStage,$ipseBackup,$ipseRuntime,$ipseEvidence)) {
        if ($outside.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or $outside -eq $root) {
            throw 'Configuration, backup, runtime and staging must be outside skill discovery roots'
        }
    }
}
if ((Test-Path -LiteralPath $ipseInstallPath) -and $ipseInstallPath -notin $ipseOldPaths) {
    throw 'Install destination already exists but was not identified as this skill'
}
foreach ($old in $ipseOldPaths) {
    Assert-IpseChildPath -Path $old -Parents $ipseManagedRoots
    if ((Get-Item -LiteralPath $old -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Handle this symlink/junction explicitly before installation'
    }
    foreach ($other in $ipseOldPaths) {
        if ($old -ne $other -and $old.StartsWith($other.TrimEnd('\','/') + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Nested duplicate skill directories need an explicit retirement plan'
        }
    }
}
New-Item -ItemType Directory -Path $ipseBackup,(Split-Path -Parent $ipseInstallPath) -Force | Out-Null
$ipseMoved = @()
$ipsePlaced = $false
try {
    foreach ($old in $ipseOldPaths) {
        $destination = Join-Path $ipseBackup ('retired-' + $ipseMoved.Count)
        Move-Item -LiteralPath $old -Destination $destination
        $ipseMoved += [pscustomobject]@{ Original=$old; Backup=$destination }
        $ipseMoved | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ipseEvidence 'retirement-map.json') -Encoding utf8
    }
    Move-Item -LiteralPath $ipseStagedSkill -Destination $ipseInstallPath
    $ipsePlaced = $true

    $ipsePackageManifest = Get-Content -LiteralPath (Join-Path $ipseInstallPath 'package-manifest.json') -Raw | ConvertFrom-Json
    foreach ($entry in $ipsePackageManifest.files.PSObject.Properties) {
        $file = Join-Path $ipseInstallPath $entry.Name
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value.sha256 -or (Get-Item -LiteralPath $file).Length -ne $entry.Value.bytes) {
            throw "Installed file differs from package: $($entry.Name)"
        }
    }
    $ipseAfter = @(Find-IpseSkill -Roots $ipseDiscoveryRoots | Sort-Object -Unique)
    if ($ipseAfter.Count -ne 1 -or $ipseAfter[0] -ne $ipseInstallPath) { throw 'Single-version verification failed' }
} catch {
    if ($ipsePlaced -and (Test-Path -LiteralPath $ipseInstallPath)) {
        Move-Item -LiteralPath $ipseInstallPath -Destination (Join-Path $ipseBackup 'failed-new-install')
    }
    foreach ($item in @($ipseMoved | Sort-Object Original -Descending)) {
        if (-not (Test-Path -LiteralPath $item.Original)) { Move-Item -LiteralPath $item.Backup -Destination $item.Original }
    }
    throw
}
```

不要把新版逐檔覆蓋進舊資料夾而留下舊腳本；上述方式整個退役舊目錄、移入已驗證的新目錄。不要對任何 Agent 的設定根目錄或整個技能／工具根目錄執行遞迴刪除。任何搬移前都要核對來源與目的地的解析後絕對路徑；涉及父目錄連結或共享根目錄時，需先核實實際目標與管理權限。

## 8. 初始化與填寫唯一 `.env`

```powershell
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\manage_skill.py') init-config
if ($LASTEXITCODE -ne 0) { throw 'Configuration initialization failed' }
if ($ipseEnvExisted -and (Get-FileHash -LiteralPath $ipseEnv -Algorithm SHA256).Hash -ne $ipseEnvBefore) {
    throw 'Existing private configuration was unexpectedly changed'
}
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\manage_skill.py') doctor
if ($LASTEXITCODE -ne 0) { throw 'Doctor check failed' }
```

Windows 路徑固定為 `Path.home()/AppData/Local/ipse-paper-research/.env`；本流程沒有用 `LOCALAPPDATA` 或任意工作目錄改變該路徑。`doctor` 基本模式檢查路徑、相依與檔案存在；加上 `--check-runtime --check-config --capabilities` 可檢查受測版本、設定格式及來源能力。未知設定僅提示並忽略，既有設定不被更改；任何離線檢查均不代表 API Key 已被供應商接受。

新建的檔案所有欄位為空，請由本機使用者填入自己的資料。既有檔案僅在使用者要求更新指定欄位時才修改；不要複製來源電腦的真實 `.env`。

| 設定名稱 | 使用時機 |
|---|---|
| `UNPAYWALL_EMAIL` | Unpaywall 與共用 DOI OA 備援必填使用者自己的有效信箱 |
| `NCBI_EMAIL` | PubMed／NCBI 建議填使用者聯絡信箱 |
| `NCBI_API_KEY` | 選填，使用使用者自己的 NCBI Key |
| `S2_API_KEY`、`CORE_API_KEY` | 有核准金鑰時填入；無金鑰可留空，公用服務可能限流 |
| `ELSEVIER_API_KEY`、`IEEE_API_KEY` | 使用相應供應商模式時設定 |
| `SPRINGER_OA_API_KEY`、`SPRINGER_META_API_KEY` | 分別對應 Springer OA／metadata 模式；`SPRINGER_API_KEY` 是既有別名 |
| `WILEY_TDM_TOKEN`、`TANDF_API_KEY` | 有合法 TDM／全文存取資格時設定 |
| `SERPAPI_KEY`、`GITHUB_TOKEN` | 選填，對應 SerpAPI／GitHub |

不要填入字面值 `your_api_key`、`...` 或範例信箱當作有效設定。缺少的選填金鑰保留空值。檔案內的研究設定會取代程序繼承值；沒有在此檔案設定的研究金鑰，不會從 shell 或其他 `.env` 補入。

若使用者尚未提供信箱／金鑰，仍可完成離線與不需金鑰的驗證；將依賴缺少資料的測試列為「待設定」，不得使用提供者帳號代測或宣稱那些模組已驗證。

## 9. 安裝後功能驗證

所有輸出保存在 `$ipseEvidence`。以下每次使用不同 manifest 路徑。批次 `paper_research.py` 的 manifest 可用 `--resume`；單來源命令的 manifest 不能交給批次續跑。單來源失敗時先遵守 `retry_at`，再用原命令與相同 output-dir、全新的 manifest 路徑重試，不要覆寫舊證據。

### 9.1 確認正式路徑與 CLI

```powershell
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') --help
if ($LASTEXITCODE -ne 0) { throw 'Installed CLI failed' }
& $ipsePython -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Installed runtime has dependency conflicts' }
```

同時重新檢查技能來源或已註冊的工具入口：

- 原生技能模式：依該 agent 的實際操作方式載入唯一目錄內的 `SKILL.md`，回報讀取到的完整路徑。
- 命令列工具模式：註冊第 1 節的 Python CLI，指定這個專用 runtime 與唯一套件路徑，並將 `SKILL.md` 提供給 agent。先透過註冊工具實際執行 `--help`，再透過同一工具執行第 9.2 節查詢。
- 遠端／容器模式：上述檢查必須發生在實際執行環境，確認 runtime、設定及輸出路徑沒有指向錯誤的主機或使用者。

在每個 agent 的有效設定中只保留一個對應入口；移除或停用指向退役版本的重複註冊。多個 agent 共用同一執行環境時，可以各自指向同一套已安裝檔案，不必複製套件。檔案測試通過不等於工具註冊成功，必須記錄 agent 真正使用的腳本絕對路徑與一次實際呼叫結果。若更新未生效，依接收端的重新載入機制處理，不要增加第二套安裝來排除問題。

### 9.2 小量多來源查詢與五種匯出

```powershell
$ipseSearchManifest = Join-Path $ipseEvidence 'search.json'
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') -q 'process optimization' --source arxiv pubmed github -n 1 --output-dir (Join-Path $ipseEvidence 'search') --manifest $ipseSearchManifest --export json jsonl csv bibtex ris --job-timeout 120
$ipseSearchExit = $LASTEXITCODE
```

檢查 exit code、3 個 job 狀態、每個來源的實際 records，以及 `search-catalog.json`、`search.jsonl`、`search.csv`、`search.bib`、`search.ris`。GitHub 是 repository 資料，不能當作論文下載成功。若某來源回傳限流或網路錯誤，記錄失敗來源與 `retry_at`；不要直接把整個安裝判定為程式故障，也不要把部分成功說成全數成功。

### 9.3 不需 API Key 的 PDF／版本驗證

```powershell
$ipseArxivManifest = Join-Path $ipseEvidence 'arxiv-pdf.json'
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\arxiv_download.py') --arxiv-id 1706.03762v7 --download --version-policy preprint --output-dir (Join-Path $ipseEvidence 'arxiv-pdf') --manifest $ipseArxivManifest
$ipseArxivExit = $LASTEXITCODE
```

檢查 PDF、`.pdf.json` 與 manifest：`structure=valid`、`identity_status=identity_verified`、`publication_version=preprint`、頁數大於零，並用實際檔案重新計算 SHA-256。先前發行驗證的這份樣本為 15 頁；網站可能調整檔案位元組，不要以「必須等於提供者舊 PDF 雜湊」作唯一驗收依據。

### 9.4 DOI 全文與快取續跑（已設定 UNPAYWALL_EMAIL 才執行）

```powershell
$ipseDoiManifest = Join-Path $ipseEvidence 'doi-pdf.json'
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') --doi 10.1371/journal.pone.0000308 --source unpaywall --download --version-policy published --output-dir (Join-Path $ipseEvidence 'doi-pdf') --manifest $ipseDoiManifest --export json ris --job-timeout 180
$ipseDoiExit = $LASTEXITCODE
if ($ipseDoiExit -eq 0) {
    $ipseBeforeResume = Get-Content -LiteralPath $ipseDoiManifest -Raw | ConvertFrom-Json
    & $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') --resume $ipseDoiManifest
    $ipseResumeExit = $LASTEXITCODE
    $ipseAfterResume = Get-Content -LiteralPath $ipseDoiManifest -Raw | ConvertFrom-Json
}
```

成功標準：身分已確認、版本為 `published`、來源／授權有紀錄、PDF 的 SHA-256 與 sidecar 相同。先前發行驗證的樣本為 5 頁，本次取得檔案仍須實測。續跑後既有成功 job 的 `history` 長度應不增加，原 PDF 雜湊及修改時間不變；不能只憑 exit 0 宣稱沒有重下載。

`needs_review` 代表檔案可解析但文章身分證據不足，需列待核對。其他金鑰供應商依實際需求另外做一筆小量查詢；403／429、公用 fallback 成功、訂閱權及 Token 是否有效要分開記錄。本文件不要求重新申請或輪替任何金鑰。

### 9.5 統一結果判讀

| 結果 | 判讀 |
|---|---|
| CLI exit `0` | 操作完成，仍須檢查 records、下載狀態與身分證據 |
| CLI exit `2` | 參數／服務／設定／metadata 錯誤，查看 manifest 或 log |
| CLI exit `3` | 下載或批次未全數完成，不算完整成功 |
| `RetryDeferred`／未到期 `retry_at` | 等供應商期限後，批次使用 resume；單來源用原命令與新 manifest 重試；不密集重試 |
| 離線測試跳過 | Windows 一律拒絕；macOS/Linux 僅接受第 6 節完整 ID 與原因相符的一項 Windows Job Object skip。任何依賴或其他 skip 均拒絕；依賴缺漏須補齊後重跑 |

## 10. 完成後交付安裝紀錄

將非私密紀錄保存至 `$ipseEvidence/INSTALL_RESULT.md` 或 JSON，至少包含：

1. OS、Python 版本與實際執行檔路徑。
2. ZIP 路徑、版本、大小、實際 SHA-256、逐檔校驗結果。
3. 唯一正式安裝路徑、接入模式、實際載入的 `SKILL.md` 或已註冊命令、腳本路徑，以及已盤點的探索根目錄與專案範圍。
4. 同名舊版的原路徑與退役備份位置；最終可探索同名數量必須為 1。無法管理的重複來源必須明列，不能宣稱完成。
5. 專用 `.env` 路徑；原先有檔案時，報告「安裝流程保持原樣」及雜湊比對結果。使用者後續主動填寫設定屬另一次有意修改，需分開記錄，不能拿填寫後雜湊誤判安裝覆寫。
6. `pip check`、離線通過／失敗／跳過數、正式 CLI 檢查、線上每個來源與每個 PDF 的結果、續跑紀錄。
7. 缺少的設定、受限網路／權限、未執行項目與下一步；不寫入真實金鑰、Token 或完整帶認證的 URL。

判定可用時，請清楚區分「技能檔案與 runtime 安裝完成」「agent 已載入或註冊唯一版本」「哪些線上服務已驗證」。如果缺少使用者信箱或 API 權限，將相應項目列為待設定，保留其他已完成結果。


### 10.1 S2 匿名、有限退避與其他來源備援

先以小量匿名請求驗證，不需要填入 S2 Key，也不修改既有 `.env`。以下使用正式安裝位置與前面確認的 Python：

```powershell
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') -q 'Attention Is All You Need' --source s2 -n 1 --s2-anonymous --s2-max-attempts 3 --s2-retry-budget 45 --s2-fallback-sources arxiv pubmed --output-dir (Join-Path $ipseEvidence 's2') --manifest (Join-Path $ipseEvidence 's2-batch.json') --export json ris
if ($LASTEXITCODE -ne 0) { Write-Warning 'S2 or alternate sources did not complete; inspect s2-batch.json and child manifests' }
```

- 預設每個 S2 API 請求最多 3 次嘗試、45 秒退避；429 無 Retry-After 時依序等待 15／30 秒。可選上限 4 次、105 秒，才會再等 60 秒；這仍不保證匿名查詢成功。批次每個工作預設 300 秒，可用 `--job-timeout` 調整。
- 匿名請求在同程序內至少相隔 5 秒；不同獨立程序不共用限速器，請依序執行。遇到超過預算的 Retry-After，記錄 `retry_at`，不得縮短服務端期限。
- `status: fallback_success` 表示替代來源成功。檢查 child manifest 的 `provider_evidence.s2.error`、`fallback_attempts`、`effective_sources` 及每筆 `sources`；不能據此宣稱 S2 已恢復或 Key 有效。
- 關鍵字備援可選 `arxiv pubmed`，DOI 備援可選 `unpaywall`（需接收端自己的 UNPAYWALL_EMAIL）。備援預設關閉；所有來源失敗或只回空集合時，S2 失敗不會被改寫成成功。
- 單來源命令 `s2_search.py` 使用不帶 `s2-` 的旗標，如 `--anonymous --fallback-sources arxiv pubmed`。DOI 全文例：`--doi 10.1371/journal.pone.0000308 --anonymous --fallback-sources unpaywall --download`；仍需檢查 PDF sidecar 的頁數、SHA-256、identity 與版本。
- 備援不支援 S2 引用排序、領域篩選或年份範圍；命令會拒絕這些組合。單一年份可轉交備援來源，結果使用各來源的相關性排序。
- `--resume` 沿用保存的 S2 選項、來源冷卻期限與 PDF 驗證。直接查詢與備援共用實際來源的期限；已成功且證據有效的工作不重新下載。獨立單來源命令不會自動載入舊 manifest，下一次呼叫前須自行遵守其 `retry_at`。
- `--anonymous` 首次請求就不送 S2 Key；不會先測 Key 再匿名。預設帶 Key 模式若 403，匿名轉換也計入總嘗試次數並留下紀錄。TLS 驗證保持啟用；S2 優先遵守 Requests 的 CA bundle 設定，沒有時可用既有 `SSL_CERT_FILE`。

詳見套件內 `references/s2-api.md`。本版包含 S2 離線回歸測試；接收端的即時 403／429 應與程式測試、備援及憑證有效性分開記錄。

## 11. macOS／Linux 執行環境

本版程式有以下路徑設計，但發行時未在原生 macOS／Linux 執行完整安裝；目標 agent 必須實測後才能宣稱通過。

| 項目 | macOS | Linux |
|---|---|---|
| 唯一套件 | `<Agent 選定的技能或工具根目錄>/ipse-paper-research` | `<Agent 選定的技能或工具根目錄>/ipse-paper-research` |
| 唯一私密設定 | `~/Library/Application Support/ipse-paper-research/.env` | `~/.config/ipse-paper-research/.env` |
| 建議 state／runtime／備份 | 同一 `Application Support/ipse-paper-research` 下的子目錄 | `~/.local/share/ipse-paper-research` 下的子目錄 |
| venv 執行檔 | `<venv>/bin/python` | `<venv>/bin/python` |

將 Windows 流程改用目標 shell 執行，保留校驗、暫存測試、正式切換及設定保留的順序；離線驗收必須使用第 6 節的平台規則，不沿用 Windows 零 skip 條件。macOS/Linux 只允許指定的 Windows Job Object 測試及原因，任何依賴或其他 skip 仍判失敗。ZIP SHA-256 可使用 `shasum -a 256`（macOS）、`sha256sum`（Linux）或 Python `hashlib`；必須先與第 2 節固定值相符，再執行 ZIP 內程式。

以下 `<python>`（本機 Python 3.11+）、`<stage>`（空的暫存目錄）、`<venv>`、`<zip>`、`<evidence>` 由 agent 代入已核對的實際絕對路徑；`<evidence>` 必須在技能探索目錄之外，並先保存第 6 節的驗收器。路徑有空白時務必引用：

```bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUTF8=1
"<python>" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 'Python 3.11+ is required')"
# 1. 先比對 ZIP 雜湊與大小，再執行 ZIP 內任何程式。
"<python>" -c "import hashlib, sys; data = open(sys.argv[1], 'rb').read(); sys.exit(0 if (hashlib.sha256(data).hexdigest(), len(data)) == (sys.argv[2], int(sys.argv[3])) else 'ZIP SHA-256 or size mismatch')" "<zip>" 46c8241f0c38971ec2fe2bb52f25e48a2eeb2657bb22ba5afe1cbfdc40fa2069 440210
# 2. 解壓到暫存目錄並逐檔驗證。
mkdir -p "<stage>" "<evidence>"
"<python>" -m zipfile -e "<zip>" "<stage>"
"<python>" -X utf8 "<stage>/ipse-paper-research/scripts/manage_skill.py" verify "<zip>"
# 3. 驗證通過後才建立環境、安裝依賴並執行離線驗收。
"<python>" -m venv "<venv>"
"<venv>/bin/python" -m pip install -r "<stage>/ipse-paper-research/scripts/requirements.txt" -r "<stage>/ipse-paper-research/scripts/requirements-test.txt"
"<venv>/bin/python" -m pip check
"<venv>/bin/python" -X utf8 "<evidence>/accept_offline_tests.py" --self-test > "<evidence>/acceptance-self-test.json"
"<venv>/bin/python" -X utf8 "<evidence>/accept_offline_tests.py" --tests "<stage>/ipse-paper-research/tests" --expected-tests 684 --report "<evidence>/offline-acceptance.json" > "<evidence>/offline-tests.log" 2>&1
```

不要直接套用 Windows/Python 3.12 的完整 lock 到另一平台。通過暫存驗證後，按實際清單退役同名舊版、移入唯一正式位置，再使用正式路徑執行 `init-config`、`doctor` 與第 9 節測試。macOS/Linux 新建 `.env` 的初始化器會設為使用者讀寫權限。若系統管理員、團隊設定或插件另有同名來源，仍須依實際管理方式處理重複入口。

## 12. 2.2.12 變更與驗收

本版處理一個線上確認的問題：同一網路的瀏覽器可開啟全文的 Elsevier 訂閱文章，Elsevier API 對 PDF 請求只回首頁（`X-ELS-Status: WARNING - Response limited to first page ...`），但同一個 Key、同一個網路位址請求 XML 全文（`view=FULL`）時會回完整文章。2.2.11 只請求 PDF，因此回報為無法取得。

- Elsevier 下載（API 與 `--scrapling` 兩條 DOI 路線）：PDF 只有首頁時，改以 `view=FULL` 請求全文 XML。Elsevier 只對有授權的請求端（開放取用，或它認得的訂閱，例如機構網路位址）提供此檢視；沒有授權時回 HTTP 400，文章維持無法取得，OA 後備照常執行。
- XML 只在下列條件都成立時保存：是 Elsevier 全文回應、文章本文不為空（只有摘要會拒絕）、標示的 DOI 與要求相同（不同 DOI 拒絕，缺 DOI 標為 `needs_review`）。含 DTD 或 entity 宣告的 XML 不解析。
- 與 PDF 同名的三個檔案：原封不動的 `.xml`、證據 sidecar `.xml.json`（`elsevier-xml-evidence-v1`）、可閱讀的 `.html`。HTML 不含腳本、附嚴格的 Content-Security-Policy，呈現章節、MathML 公式、表格與參考文獻，**不含圖片**，版面與頁碼也不同於出版 PDF。
- run manifest 以 `artifact_kind: fulltext_xml` 與 `readable_html` 記錄；下載摘要另行標示以全文 XML 取得的篇數。`--version-policy` 適用（`item-stage` S100 為 accepted，S200–S350 為 published）。
- 已保存且仍有效的 XML 可直接重用而不再連線；HTML 遺失或被改動時重建，改動過的舊檔另存為 `.previous-<hash>.html`。批次 `--resume` 只在 XML、sidecar 與 HTML 都完好時沿用結果。
- 原本已能取得的完整 PDF 照舊保存為 PDF，不會改取 XML。

完整回歸測試由 665 項增為 684 項（新增 `test_release_2212_elsevier_xml.py`，使用合成 XML）。PDF sidecar 仍為 schema v3，`article-evidence-v7` 判定規則不變。各項細節、線上證據與已知限制見套件內 `references/validation.md` 與 `SKILL.md`（Elsevier full-text XML）。

接收端須重新執行第 6 節完整驗收，不把上一版結果當成本版測試。正式安裝維持單一入口、保留專用 `.env`，分享包只含全空值設定範本。歷史版本保留原 ZIP、指南與雜湊；不將舊版放進技能探索目錄。

本版的線上檢查只在 2026-12-12、一個被 Elsevier 認得訂閱的網路位址與一組設定下進行：四篇訂閱文章取得全文 XML、一篇開放取用文章仍取得 PDF、一篇未訂閱文章被拒（HTTP 400）。這不代表其他網路、Key 或文章的授權狀態。下列線上範例供接收端按自身授權執行。

### 12.1 離線驗收

執行第 6 節完整 suite 及驗收器，保留 `offline-tests.log`、`offline-acceptance.json`、`acceptance-self-test.json`。`--self-test` 只使用合成的測試摘要驗證接受／拒絕規則，不讀私密設定、不連外，也不能取代原生 OS 的完整 suite。安裝版與解壓版的發行端測試結果、依賴與來源雜湊應以同版發行驗證紀錄為準，不把上一版紀錄當成本版驗收。

### 12.2 原有搜尋與離線預檢



先執行離線診斷與計畫，不會發出 API 請求或寫入查詢結果：

```powershell
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\manage_skill.py') doctor --check-runtime --check-config --capabilities
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') --capabilities
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') -q 'chemical process optimization' --source crossref openalex --plan
```

`--plan` 回傳 0 表示本機前置條件成立，2 表示有本機阻擋因素；都不是 Key／服務／全文權限驗證。缺少相依套件時仍可執行這些標準庫診斷命令。`--capabilities` 回傳全部 16 個批次來源，含搜尋與 PDF 能力差異。

經使用者授權實際搜尋後，可執行：

```powershell
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\paper_research.py') -q 'chemical process optimization' --source crossref openalex --openalex-anonymous -n 2 --output-dir (Join-Path $ipseEvidence 'discovery') --export json bibtex ris csv
& $ipsePython -X utf8 (Join-Path $ipseInstallPath 'scripts\openalex_search.py') --doi 10.7717/peerj.4375 --anonymous --output-dir (Join-Path $ipseEvidence 'openalex-doi') --export json
```

Crossref 與 OpenAlex 只提供書目與 OA/PDF 連結線索，不實作 PDF 下載。`--download` 會明確拒絕；需要全文時使用既有 DOI 下載來源並驗證 PDF。搜尋上限為單頁 100 筆，保留總數與截斷標記；不自動啟用深度 cursor、註冊帳號或購買配額。

既有可選設定 `CROSSREF_EMAIL`、`OPENALEX_API_KEY` 都使用原專用 `.env`；未設定時可走公開／匿名查詢，現有設定檔不必為此次升級而改動。完整說明見 `references/discovery.md`。既有功能的回歸覆蓋與驗證界線見 `references/validation.md`；不將測試通過解讀為所有遠端服務、Key 或全文權限已驗證。


### 12.3 保留的執行契約


- 批次 manifest 保存原始匯出格式與路徑；普通 `--resume` 更新所有已保存格式，明確提供 `--export` 時採加法。舊 manifest 只能回復標準相鄰檔名的既存匯出，無法猜測已移走或改名的檔案。
- `--plan` 逐一檢查明確要求的 S2 備援。主來源可能可用而備援缺 email；以 `fallbacks` 和整體 `locally_ready` 判斷完整要求。
- ArXiv API 的跨程序鎖及三秒間隔使用私密設定旁的 `http-state/arxiv.json`、`http-state/arxiv.lock`。它們只含時間戳／鎖，不是另一份設定或 API Key；不要搬入技能包。執行使用者需有該目錄寫入權限。
- 批次按 HTTP origin 保存限流期限，跨來源別名與續跑仍遵守；一般 PDF 403 可繼續其他有限候選，明確限流不提前重試。
- PDF 首頁可辨識出版頁首 DOI 與其他文字同列的衝突；書目中的引用 DOI 有反例測試。此啟發式仍不能代替掃描 PDF／特殊版面的人工核對。
- 批次資料夾整個搬移或改名後，`--resume` 會在新位置續跑並在 manifest 的 `relocations` 留下紀錄；輸出資料夾另放且已搬走時，以 `--output-dir` 指定新位置。
## 13. 回復方式

若正式切換後才發現環境問題：保留驗證 log；將本次新版移至技能探索目錄之外；依 `retirement-map.json` 找回原先的正式版本，僅恢復要啟用的那一套。不要同時恢復所有歷史重複版本。不要回寫或覆蓋專用 `.env`；Python runtime 可切回原紀錄的解譯器。

如果第 7 節在切換交易中失敗，範例會嘗試回復到切換前狀態；該狀態可能仍有原本的重複版本，所以應報告失敗並重新處理，不能視為已達成單一版本。

本文件是技能 ZIP 外的交接文件。SHA-256 檔的第一列校驗技能 ZIP，第二列校驗本文件；不得混用不同版本的檔案。後續正式更新應使用新版本號，並同步更新 ZIP 雜湊與驗證紀錄。

## 14. 驗證界線與交付紀錄

指南中的驗收器合成自測僅驗證安裝判定規則。Windows 切換與回復程序沿用前版已演練的內容；若此次未改該程序，不把前版演練重新標示為本輪重做。接收端仍須依本文件執行自己的校驗、測試及唯一入口檢查。

發行端與接收端的驗證紀錄應分開保留。本版的套件與設定隔離、完整離線 suite、逐檔校驗及重封裝一致性均需按上述步驟驗收；原生 macOS/Linux、不同 agent 註冊及另一台電腦安裝必須在該環境實測。金鑰接受、匿名可用、替代來源成功與 PDF 存取是不同結果，不得由離線測試或舊版線上結果推定遠端可用性。
