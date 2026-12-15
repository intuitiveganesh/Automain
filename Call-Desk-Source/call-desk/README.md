# AI call desk

Open **index.html** in a modern browser after extracting the ZIP. The frontend runs offline without a build, package installation, login or API key.

## Try the demo

1. Choose **Priority**. The initial seven sample calls narrow to three open follow-ups.
2. Select a caller and review the summary, assigned person and due time. On a phone, use **Back to inbox** to return.
3. Open the transcript and WhatsApp draft. Edit the text and use **Copy message**. If clipboard access is unavailable, the browser selects the message for manual copying.
4. Assign a task, resolve it, then find it under **Resolved** and reopen it. **Export CSV** exports only the current search and filter results.
5. Under **Agents**, edit a greeting or pause an agent. Enable the follow-up caller and tick the simulated permission box to try a callback.
6. Under **Costs**, edit the monthly assumptions in rupees. The example inputs yield ₹2,550 delivery cost against ₹2,499 collected, a ₹51 loss before taxes and overhead.
7. **Setup** changes the demo business name and approved-answer notes. Existing manually edited messages keep their text. Reset demo restores all sample settings and calls.

## Change the branding

Edit `brand` in **src/config.js**. The sidebar, mobile header, tab title and export filename read this value. The sample business is a separate workspace setting. The waveform is a generic line icon in `src/icons.js`.

Reload **index.html** after an edit. To update the two standalone files, run the mockup builder below. Keep the folder and output filenames generic so they can be shared across brands.

## Preview files

| File | How to use it |
| --- | --- |
| mockups/Call-Desk-Desktop.html | Interactive 1366 × 992 desktop workspace. Use the View menu to jump to any of nine states. |
| mockups/Call-Desk-Mobile.html | Interactive 390 × 844 handset. On wide screens it opens three independent views side by side. Select a single view on smaller screens. |

Each HTML mockup includes its own scripts and styles. Open it directly in a browser. The frames start from fresh examples, and changing views clears preview edits. Use the main app to keep changes between sessions when browser storage is available. Browser storage for locally opened files varies. If needed, run `python -m http.server 8000 --bind 127.0.0.1` from this folder, then visit `http://127.0.0.1:8000/`.

## Developer commands

Node.js 20 or later is sufficient for these optional commands. Run them in the extracted project root.

```sh
node tools/build-mockups.mjs
node --test tests/call-desk.test.mjs
```

| Path | Responsibility |
| --- | --- |
| index.html | Page shell and ordered local script tags |
| src/config.js | Brand, product, storage key and example business |
| src/fixtures.js | Fictional callers, transcripts, agent templates and staff |
| src/icons.js | Inline SVG strokes |
| src/model.js | Filtering, callback checks, draft text, calculator and CSV formatting |
| src/views.js | HTML for the shell and screens |
| src/app.js | Browser events, dialogs, local persistence and downloads |
| src/styles.css | Responsive layout, controls and mobile navigation |
| tools/preview.html | Preview frame template used by the builder |
| tools/build-mockups.mjs | Generates both self-contained HTML mockups |
| tests/call-desk.test.mjs | Eight dependency-free tests |
| HANDOFF.md | Starter prompt and verification checklist for the next coding session |

## Scope

All calls, intent labels, priorities, transcripts and summaries come from fictional examples. There is no backend, live calling, recording, AI inference, CRM sync, message delivery or authentication. The cost fields are editable examples. No provider prices are fetched. Use sample data only.
