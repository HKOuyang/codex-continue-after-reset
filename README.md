# Codex Continue After Reset

<img src="assets/app-icon.svg" width="104" align="right" alt="Terminal chevron and infinity symbol inside a cloud">

**Automatically resume Codex chats after the five-hour usage limit resets.** Pick the chats you want to continue and let the macOS helper wait for quota. It picks up in the same chat and can continue across multiple resets.

## Requirements

- macOS 15 or later and Apple Command Line Tools or Xcode
- Python 3.11 or later
- The ChatGPT desktop app with Codex, installed in Applications or your user Applications folder
- A signed-in ChatGPT account with Codex usage windows

The companion uses the Codex CLI bundled with the desktop app. App Server capabilities vary by Codex version. [Codex App Server documentation](https://learn.chatgpt.com/docs/app-server)

## Install

From the repository root, run:

```sh
python3 scripts/setup.py install
```

The script builds and ad hoc signs the app, installs it in `~/Applications`, and registers a per-user LaunchAgent. It uses the Python interpreter that ran the installer. Open **Codex Continue After Reset** from Spotlight or Finder.

If you installed the earlier **Quota Reprise** build, run the uninstall command below before installing this version. Saved selections carry over.

## Use

1. Check **Resume** beside a running or usage-limited chat. Use **Refresh** to pick up recent changes.
2. Keep your Mac awake, logged in, and online. The display can turn off, and you can close the picker.
3. If the picker shows that another Codex client owns the chat, close the chat in that client so the helper can take over.

The helper checks quota approximately once a minute while idle. It waits until the reported usage windows have room, including the five-hour and weekly windows when available, then sends a continuation in the same chat. If that continuation hits another usage limit before producing a final answer, the helper waits and retries. If the chat finishes, changes independently, or asks for input or approval, automatic retries stop. An unconfirmed send requires checking the chat in Codex before proceeding. The helper runs one continuation at a time.

The helper runs when you are signed in to macOS. If the Mac sleeps through a reset, checks resume after it wakes. Cloud and remote chats are outside the local picker’s scope.

## Build and test

```sh
python3 scripts/setup.py build
python3 -B -m unittest discover -s tests -v
```

The app is built in `build/`. The tests simulate account and chat responses and use a temporary state directory.

## Uninstall

Quit the picker and let any active continuation finish, then run:

```sh
python3 scripts/setup.py uninstall
```

See the [privacy notes](docs/privacy.md) to remove local selections and review which files are safe to share.

## Related projects

Codex Continue After Reset was written independently for a local macOS workflow using the documented Codex App Server. Other projects address the same problem.

- [Codex Reset](https://github.com/boyso/codex-reset) is a Swift menu-bar companion. Its README was a reference for the existing user experience.
- [progressrdx/codex-auto-resume](https://github.com/progressrdx/codex-auto-resume) provides a local browser dashboard for monitoring a selected Codex task.
- [lutzkind/codex-auto-resume](https://github.com/lutzkind/codex-auto-resume) is an archived CLI plugin that used Codex lifecycle hooks.

## License

[MIT](LICENSE). This is an independent project and is unaffiliated with OpenAI.
