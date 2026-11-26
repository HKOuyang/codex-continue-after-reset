# Privacy and local data

The picker reads local Codex chat metadata, recent turn status and allowance information through the bundled Codex App Server. The app displays chat titles and working directories. When a chat has no title, Codex’s preview may supply a short excerpt for the picker label.

For selected chats, the helper stores identifiers, display titles, working directories, an account fingerprint, and scheduling state in `~/Library/Application Support/Quota Reprise/state.json`. The data folder keeps its original name so selections carry over. Treat this file as private. The fingerprint is used to avoid sending a continuation after an account switch. The helper uses the existing Codex sign-in. The companion adds no telemetry, uploads, or account credential storage of its own. Continued chats use the normal Codex service.

The installer generates an app bundle and LaunchAgent with local filesystem paths. Publish the source files in this repository. Keep generated app bundles, installed plists, Codex state and auth files, Terminal logs, and screenshots of real chats out of commits and issue reports. Tests use fictional chats and account identifiers.

To erase stored selections and statuses, uninstall the helper and move the **Quota Reprise** folder under `~/Library/Application Support` to the Trash. This is the companion’s data folder. Codex keeps chat history separately.
