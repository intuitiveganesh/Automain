# Coding handoff

## First prompt for Codex or Claude

> Read README.md and the source files in src. Run the existing tests before changing anything. Treat the source as a responsive, offline prototype. Keep the configurable brand separate from the demo business. Work on the requested change in the source files, regenerate both mockups with node tools/build-mockups.mjs and run node --test tests/call-desk.test.mjs. Check the desktop and phone layouts and report the changed files, test results and any remaining limitations. Keep sample data fictional and leave real calls, messaging and paid services disconnected unless explicitly requested.

## Acceptance checks

- Verify the same brand in the app title, the sidebar, phone header, mockup titles and downloaded CSV filename.
- Check the inbox at desktop width and at 390 px. Open the first call. Verify the Marathi draft can be copied and closed without the bottom navigation covering either button.
- Assign a follow-up due today, then resolve it. The priority count should fall by one. Reopen the record and check that it returns to the open list.
- Search Hindi while Priority is on. The initial dataset should show one result. Confirm the corresponding export contains one data row plus headers.
- Check the disabled agent state and the callback permission checkbox. Verify that the demo places no calls.
- Switch between Agents, Costs, Setup and Inbox. Check that the main app retains changes after refresh when storage is enabled.
- Verify the two generated HTML previews open with the network disconnected. Edits inside each preview are temporary.

## Integration boundaries

The sample data lives in src/fixtures.js. Model functions in src/model.js are independent of the browser. The loadData and save functions in src/app.js currently read or write one browser-local snapshot. A future backend can expose authenticated, workspace-scoped records through an adapter at that boundary. Keep provider keys on a server. Treat the demo permission checkbox as simulated data only.
