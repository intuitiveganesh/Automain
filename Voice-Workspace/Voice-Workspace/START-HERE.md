# Voice Workspace • development kit

## Explore the designs

Open the HTML files in `mockups/` in a regular browser. No installation or sign-in is needed. Each file includes its own HTML, styles and JavaScript. Changes use browser storage when available. Use sample data only.

| File | What to try |
|---|---|
| [Workspace-Web.html](mockups/Workspace-Web.html) | Change workspace, choose a template, simulate a call, inspect the lead and add minutes. |
| [Workspace-Mobile.html](mockups/Workspace-Mobile.html) | Open a task, read a conversation and use More to access management screens. |
| [Call-Desk.html](mockups/Call-Desk.html) | Review the call inbox, assign work, inspect a message draft and export sample calls. |
| [Billing-Lab.html](mockups/Billing-Lab.html) | Exercise an order, replay a confirmation, review the ledger and try cost assumptions. Price comparisons are illustrative. |

The mockups and Python app are separate. The interactive HTML pages contain fictional examples. Their records do not populate the server. The mobile UI is responsive web software. This kit does not include native app binaries.

## Change the display name

All four mockups and the application use **Your Brand** as the initial label. The wave symbol is a generic icon. To set the name once, run these commands from a fresh extracted copy. Replace Cloud Desk with your preferred name. The first command lists the affected files.

```powershell
py -3.12 set_brand.py "Cloud Desk" --check
py -3.12 set_brand.py "Cloud Desk"
```

Use `python3` in place of `py -3.12` on macOS or Linux. This changes display text, page titles, the app manifest, API title, checkout label, demo receipt and export name. Trial workspace names and sample people remain fictional. The script leaves neutral environment and header names stable.

## Run the application on Windows

Use Python 3.12. Run these commands from the folder containing this document. They use a project-specific virtual environment without changing PowerShell execution policy.

```powershell
cd saas
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe run_local.py
```

Choose a temporary setup code at the first prompt. Open [the app](http://127.0.0.1:8100), choose **Create an account** and use that code plus a separate account password. Use a fictional address with the reserved `example.test` domain. The first user administers the pilot. Stop the server with Ctrl+C. No cloud keys are required for the local practice flow.

See [saas/README.md](saas/README.md) for macOS, Linux, Docker, API contracts, staging options and limitations. The source includes tests for the backend, JavaScript handlers and a separate Playwright smoke test. The browser test requires an installed Chromium browser.

## Continue development

Open the extracted root in an approved editor. Start with [ARCHITECTURE.md](ARCHITECTURE.md), [GUIDELINES.md](GUIDELINES.md) and [DEVELOPER-HANDOFF.md](DEVELOPER-HANDOFF.md). The code lives in the GitHub repository; changes reach `main` only through a reviewed pull request. Do not copy personal credentials, live databases or customer information into this project. Use a device and coding account authorized for this work.
