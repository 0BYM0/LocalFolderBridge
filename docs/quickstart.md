# Install and ask your first question

[Home](../README.md) · [简体中文](quickstart.zh-CN.md) · [Privacy](../PRIVACY.md)

## Check access first

Choose [Tunnel for ChatGPT](../ChatGPT/README.md) or [Paired for Gemini](../Gemini/README.md). Read the eligibility section of that guide **before** creating credentials. A local install does not grant access to a platform feature. No browser extension is needed for the native route.

## Start from a Windows download

Use Windows 10 or 11 x64 and a local NTFS folder. The [Tunnel](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-Tunnel-Windows-x64.exe) and [Paired](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/LocalFolderBridge-Paired-Windows-x64.exe) packages include Python. For a development environment, skip to [Run from source](#run-from-source).

1. Download one EXE and [SHA256SUMS.txt](https://github.com/0BYM0/LocalFolderBridge/releases/download/v0.1.1/SHA256SUMS.txt) from the [release page](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.1). In PowerShell, open the download folder and compare the full hash to the line for that filename.

   ```powershell
   Get-FileHash -Algorithm SHA256 -Path '.\LocalFolderBridge-*-Windows-x64.exe' | Format-List Path, Hash
   ```

   Both downloads are unsigned. A checksum verifies file contents. It cannot authenticate the publisher. Stop if the source is unclear, the hash differs or Windows reports a threat. Keep security protections enabled.

2. Double-click the download. Choose a **new local folder that only you can write to**, then click **Extract** (解压). The default is a new folder next to the download. Choose a short path outside synced or shared folders. If the directory exists, choose a different name.
3. Open that folder and run `LocalFolderBridge-Tunnel.exe` or `LocalFolderBridge-Paired.exe`. Use this inner EXE on subsequent runs. Keep `_internal` and the other files in place. For missing `VCRUNTIME140` or `MSVCP140`, install the [latest v14 x64 runtime](https://aka.ms/vc14/vc_redist.x64.exe) from [Microsoft](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist). Avoid third-party DLL downloads.
4. Paired needs a [separate ngrok installation](../Gemini/README.md#install-ngrok). Tunnel includes its connection client. Starting either program leaves sharing off.

### Optional offline self-test

Open PowerShell in the extracted folder. The check uses local fixtures, without a live account.

```powershell
$app = Get-ChildItem -File -Filter 'LocalFolderBridge-*.exe'
if (@($app).Count -ne 1) { throw 'Open one extracted program directory' }
$check = Start-Process -FilePath $app.FullName -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$check.ExitCode
```

Exit code `0` means local checks passed. Paired checks the arguments used to start ngrok, without needing the client. Account access, network reachability and web chat behavior need separate testing.

## Launch and connect

Keep the app open. Both samples are under `examples` in the extracted folder. Replace `C:\lfb` below with the path to your own folder.

1. Finish the [Tunnel connection](../ChatGPT/README.md) or [Paired connection](../Gemini/README.md).
2. Select **本次连接持续只读…** (Continuous read-only for this connection) and **＋ 选择主目录** (Select root). Pick **only** `C:\lfb\examples\greenhouse`. Keep the option to allow the PDF text layer off. Review the scope, then use the button that explicitly grants access.
3. Open a new web chat and select your connected app. Send the question below, adjusting the full path if necessary. Correct a path mismatch in the question instead of sharing a larger folder.

> In C:\lfb\examples\greenhouse, which plant had the highest germination rate on day seven? Show the calculation, the observation ID and the two source paths.

## Check the answer

[The note](../examples/greenhouse/observation.md) gives observation **NW-4729**. [The table](../examples/greenhouse/data/day-seven.csv) shows **Basil, 36 of 40, or 90%**. Mint was 70% and perilla was 77.5%. Require both relative paths and check them yourself. If persistence matters, reopen the same chat and verify the answer is still there.

Click **撤销此项** (Revoke this root) or **断开并清空** (Disconnect and clear). Confirm there are no remaining shares in the desktop window. Ending a chat is insufficient. Disconnecting cannot recall results already delivered to the provider.

## Limits

| Source | File size ceiling | What to check |
|---|---:|---|
| Text, CSV, Markdown and code | 8 MiB | Long files may require more than one read. |
| PDF | 32 MiB | Scans, columns and charts can be misread. Confirm the page image. |
| DOCX or XLSX | 16 MiB | Formatting, formulas and hidden content can be omitted. |
| PPTX | 24 MiB | Text and the visual slide can differ. |
| JPEG, PNG, GIF, BMP or WebP | 16 MiB | Pixel, page, time and output budgets still apply. |

These are upper bounds. A listed file may be metadata-only, skipped, encrypted, too large, changed or only partially processed. Review continuation and skip notices before drawing conclusions. A search result is not a completeness guarantee.

## Common problems

- **The app is missing in chat.** Recheck the platform requirements, account and workspace. Do not put a credential into a chat to test it.
- **A directory is refused.** Pick a narrow, ordinary local folder. A drive root, home directory, protected location, link or cloud placeholder may be rejected. Copy only sanitized samples to a fresh local folder.
- **No answer or an incomplete answer.** Compare the local activity with the UI, note any skipped or unprocessed files, and verify sources. Disconnect before troubleshooting. Never paste a raw log or private path into an issue.
- **Installation or preparation fails.** Check the Python version, write permissions, index access and hashes. For local builds and tests, see [Contributing](../CONTRIBUTING.md).

## Run from source

Use Windows x64, a local NTFS folder and **64-bit CPython 3.12** with Tcl/Tk and pip. Install Python from [python.org](https://www.python.org/downloads/windows/) if needed. The lock files target standard CPython 3.12 for Windows x64 only. The desktop UI is in Simplified Chinese. Each English guide translates the controls you need.

### Set up Python

Extract the full source tree into a short, writable path such as `C:\lfb`. Avoid network drives, synced folders and deeply nested paths. The root is the folder containing `README.md`, `ChatGPT`, `Gemini` and `examples` directly. If extraction adds an outer folder, adjust all paths accordingly. Open PowerShell there. Enter the adapter folder **once**.

```powershell
Set-Location -LiteralPath 'C:\lfb\ChatGPT'
# For Paired, use C:\lfb\Gemini instead.
```

Check your interpreter before installing anything. If `python` points elsewhere, use the full path to a verified Python 3.12 interpreter after the PowerShell call operator `&`.

```powershell
python -c "import sys, struct, tkinter; assert sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8; print(sys.version, tkinter.TkVersion)"
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: --require-hashes -r requirements-lock.txt
& $py -m pip check
& $py -B -X utf8 build.py --prepare
```

Run the commands one at a time. Stop on the first error. Do not share an environment between the two adapters. No activation, administrator rights or changes to PowerShell policy are needed for these Python commands.

The first install contacts PyPI. Preparation retrieves pinned English and Simplified Chinese OCR data and, for Tunnel, the official Windows tunnel client from GitHub. The scripts check hashes. A mismatch is a reason to stop. Never skip the check or disable certificate verification. See [build inputs](../THIRD_PARTY.md).

### Check the source installation

```powershell
& $py -B -X utf8 main.py --self-test
$LASTEXITCODE
```

Expect a list of successful checks in Chinese and exit code `0`. The app uses temporary fictional data and local test endpoints. A pass checks local behavior only. This step needs no service token, external tunnel or active chat.

### Start the source version

```powershell
& $py -B -X utf8 main.py
```

Keep the window open while connected. To start later, return to the same adapter folder and run `& .\.venv\Scripts\python.exe -B -X utf8 main.py`. The app does not restore past directory grants.

Continue with [Launch and connect](#launch-and-connect).
