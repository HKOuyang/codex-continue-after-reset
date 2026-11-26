"""Build and install the macOS companion for the current user."""

import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

APP = "Codex Continue After Reset"
LABEL = "local.quota-reprise"
ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable).absolute()
APP_NAME = f"{APP}.app"
PLIST_NAME = f"{LABEL}.plist"
BACKEND = Path("Contents/Resources/resume.py")
ICON = "AppIcon.icns"
DOMAIN = f"gui/{os.getuid()}"
SERVICE = f"{DOMAIN}/{LABEL}"


class SetupError(Exception):
    pass


def write_plist(path, values, mode="wb"):
    with path.open(mode) as handle:
        plistlib.dump(values, handle)


def compile_appkit(source, binary, sdk):
    subprocess.run([
        "/usr/bin/xcrun", "--sdk", "macosx", "clang", "-O2", "-fno-modules", "-fobjc-arc",
        "-isysroot", sdk, "-mmacosx-version-min=15.0", "-framework", "AppKit", "-framework",
        "Foundation", str(source), "-o", str(binary),
    ], check=True)


def build_icon(output, sdk):
    with tempfile.TemporaryDirectory() as directory:
        renderer = Path(directory) / "render-icon"
        iconset = Path(directory) / "AppIcon.iconset"
        iconset.mkdir()
        compile_appkit(ROOT / "scripts" / "render-icon.m", renderer, sdk)
        subprocess.run([str(renderer), str(ROOT / "assets" / "app-icon.svg"), str(iconset)], check=True)
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(output)], check=True)


def build_app(directory):
    app = directory / APP_NAME
    contents = app / "Contents"
    binary = contents / "MacOS" / APP
    binary.parent.mkdir(parents=True, exist_ok=True)
    (app / BACKEND).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "src" / "resume.py", app / BACKEND)

    sdk = subprocess.check_output(
        ["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True
    ).strip()
    compile_appkit(ROOT / "src" / "main.m", binary, sdk)
    build_icon(contents / "Resources" / ICON, sdk)
    write_plist(contents / "Info.plist", {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleExecutable": APP,
        "CFBundleIdentifier": LABEL,
        "CFBundleName": APP,
        "CFBundleDisplayName": APP,
        "CFBundleIconFile": ICON,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "3",
        "LSMinimumSystemVersion": "15.0",
        "NSHighResolutionCapable": True,
        "ResumePythonExecutable": str(PYTHON),
    })
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)
    return app


def installed_paths():
    home = Path.home()
    return home / "Applications" / APP_NAME, home / "Library" / "LaunchAgents" / PLIST_NAME


def agent_config(app):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(PYTHON), "-I", "-B", str(app / BACKEND), "tick"],
        "StartInterval": 60,
        "RunAtLoad": True,
        "LimitLoadToSessionType": "Aqua",
        "ProcessType": "Background",
    }


def launchctl(*arguments, quiet=False):
    return subprocess.run(
        ["/bin/launchctl", *arguments],
        capture_output=quiet, check=not quiet,
    )


def install():
    app, agent = installed_paths()
    if any(path.exists() or path.is_symlink() for path in (app, agent)):
        raise SetupError("An install destination already exists. To replace a matching copy, run uninstall first.")

    app.parent.mkdir(parents=True, exist_ok=True)
    agent.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".quota-reprise-", dir=app.parent) as staging:
        staged_app = build_app(Path(staging))
        staged_app.rename(app)
        wrote_agent = False
        try:
            with agent.open("xb") as handle:
                wrote_agent = True
                plistlib.dump(agent_config(app), handle)
            launchctl("bootstrap", DOMAIN, str(agent))
        except BaseException:
            if wrote_agent:
                agent.unlink(missing_ok=True)
            shutil.rmtree(app)
            raise
    print(f"Installed {app}")
    print(f"Loaded {LABEL}. Open {APP} from Spotlight or Finder.")


def require_matching_install(app, agent):
    if app.is_symlink() or agent.is_symlink():
        raise SetupError("An install path is a symlink. Check its destination before removing it.")
    if app.exists():
        with (app / "Contents" / "Info.plist").open("rb") as handle:
            bundle = plistlib.load(handle)
        if bundle.get("CFBundleIdentifier") != LABEL:
            raise SetupError("The application has a different bundle identifier.")
    if agent.exists():
        with agent.open("rb") as handle:
            config = plistlib.load(handle)
        arguments = config.get("ProgramArguments", [])
        if config.get("Label") != LABEL or arguments[-2:] != [str(app / BACKEND), "tick"]:
            raise SetupError("The LaunchAgent has a different label or command.")


def uninstall():
    app, agent = installed_paths()
    previous_app = app.with_name("Quota Reprise.app")
    if not (app.exists() or app.is_symlink()) and (previous_app.exists() or previous_app.is_symlink()):
        app = previous_app
    require_matching_install(app, agent)
    if not app.exists() and not agent.exists():
        print(f"{APP} is not installed.")
        return
    if launchctl("print", SERVICE, quiet=True).returncode == 0:
        launchctl("bootout", SERVICE)
    agent.unlink(missing_ok=True)
    if app.exists():
        shutil.rmtree(app)
    print("Removed the app and background helper.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "install", "uninstall"])
    args = parser.parse_args()
    if sys.platform != "darwin" or sys.version_info < (3, 11):
        parser.exit(1, "This tool requires macOS and Python 3.11 or later.\n")
    try:
        if args.action == "build":
            print(f"Built {build_app(ROOT / 'build')}")
        elif args.action == "install":
            install()
        else:
            uninstall()
    except (OSError, ValueError, plistlib.InvalidFileException, subprocess.CalledProcessError, SetupError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
