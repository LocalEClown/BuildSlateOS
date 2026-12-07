#!/usr/bin/env python3
"""Zero-terminal graphical installer/uninstaller for the BuildSlateOS Native Linux Desktop Environment.

Shows the exact 3 system files that will be installed (or removed), leaves KDE Plasma
completely untouched, and invokes a single PolicyKit (pkexec) prompt only after explicit
confirmation.
"""

from __future__ import annotations

import html
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from buildui import PRODUCT_NAME, VERSION  # noqa: E402
from buildui.backend.de_installer import (  # noqa: E402
    inspect_de_session_status,
    install_de_session,
    uninstall_de_session,
)
from buildui.paths import BuildUILogger, get_phase1_log_path  # noqa: E402


def _show_info(title: str, text: str) -> None:
    if shutil.which("kdialog"):
        subprocess.run(["kdialog", "--title", title, "--msgbox", text], timeout=300)
        return
    if shutil.which("zenity"):
        subprocess.run(["zenity", "--info", f"--title={title}", "--width=560", f"--text={text}"], timeout=300)
        return
    print(f"{title}\n{text}")


def _show_error(title: str, text: str) -> None:
    if shutil.which("kdialog"):
        subprocess.run(["kdialog", "--title", title, "--error", text], timeout=300)
        return
    if shutil.which("zenity"):
        subprocess.run(["zenity", "--error", f"--title={title}", "--width=560", f"--text={text}"], timeout=300)
        return
    sys.stderr.write(f"{title}\n{text}\n")


def _ask_yes_no(title: str, html_body: str, plain_body: str, yes_label: str, no_label: str) -> bool:
    if shutil.which("kdialog"):
        proc = subprocess.run(
            ["kdialog", "--title", title, "--yes-label", yes_label, "--no-label", no_label, "--yesno", html_body],
            timeout=600,
        )
        return proc.returncode == 0
    if shutil.which("zenity"):
        proc = subprocess.run(
            [
                "zenity",
                "--question",
                f"--title={title}",
                f"--ok-label={yes_label}",
                f"--cancel-label={no_label}",
                "--width=620",
                f"--text={plain_body}",
            ],
            timeout=600,
        )
        return proc.returncode == 0
    print(plain_body)
    ans = input(f"{yes_label}? [y/N]: ").strip().lower()
    return ans in ("y", "yes")


def main() -> int:
    logger = BuildUILogger(get_phase1_log_path(), reset=False)
    uninstall_mode = "--uninstall" in sys.argv
    info = inspect_de_session_status(HERE, logger=logger)

    files_html = "".join(f"<li><code>{html.escape(f)}</code></li>" for f in info["files"])
    files_plain = "\n".join(f"  • {f}" for f in info["files"])

    if uninstall_mode:
        ok_ask = _ask_yes_no(
            f"Uninstall {PRODUCT_NAME} Desktop Session",
            f"<html><body style='font-family:sans-serif;'>"
            f"<h3>Remove {PRODUCT_NAME} from Login Screen?</h3>"
            f"<p>This removes ONLY these 3 files (your config and games stay untouched):</p>"
            f"<ul>{files_html}</ul></body></html>",
            f"Remove {PRODUCT_NAME} from your login screen?\n\nFiles removed:\n{files_plain}",
            "Uninstall Session (asks for password)",
            "Cancel",
        )
        if not ok_ask:
            return 0
        ok, msg = uninstall_de_session(logger=logger)
        (_show_info if ok else _show_error)(f"{PRODUCT_NAME} Desktop Session", msg)
        return 0 if ok else 1

    comp = info["preferredCompositor"] or "None detected (install kwin-wayland or cage)"
    dm = info["displayManager"]
    ok_ask = _ask_yes_no(
        f"Install {PRODUCT_NAME} Native Linux Desktop Environment",
        f"<html><body style='font-family:sans-serif;'>"
        f"<h3>Install {PRODUCT_NAME} v{html.escape(VERSION)} as a Native Wayland Desktop Environment</h3>"
        f"<p><b>Detected Compositor:</b> {html.escape(comp)}<br>"
        f"<b>Detected Login Manager:</b> {html.escape(dm)}</p>"
        f"<p>Your existing KDE Plasma desktop will <b>NOT</b> be modified or removed. "
        f"After installation, log out and choose <b>BuildSlateOS</b> from the login screen session picker.</p>"
        f"<p><b>Exact system files installed (3 files):</b></p><ul>{files_html}</ul>"
        f"</body></html>",
        f"Install {PRODUCT_NAME} v{VERSION} as a Native Wayland Desktop Environment?\n\n"
        f"Detected Compositor: {comp}\nLogin Manager: {dm}\n\n"
        f"KDE Plasma stays untouched. Exact files installed:\n{files_plain}",
        "Install Desktop Session (asks for password)",
        "Cancel",
    )
    if not ok_ask:
        return 0

    ok, msg = install_de_session(HERE, logger=logger)
    (_show_info if ok else _show_error)(f"{PRODUCT_NAME} Desktop Environment", msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
