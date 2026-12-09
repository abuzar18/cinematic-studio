"""Windows toast notifications, so you hear about a finished film, a run that
needs you, or one that looks stuck, without watching the terminal.

Uses the toast API built into Windows 10/11 through PowerShell 5.1; nothing to
install. Title and text travel in environment variables, never in the command
line, so quotes in a film title can't break the script. Every notification is
also appended to the run's notifications.log, and a failed toast never stops a
render.
"""

from __future__ import annotations

import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path

log = logging.getLogger("kino.notify")

# PowerShell's own AppUserModelID: lets an unregistered script show toasts
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

_PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:KINO_TITLE)) | Out-Null
$t.Item(1).AppendChild($x.CreateTextNode($env:KINO_BODY)) | Out-Null
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:KINO_APP).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def toast(title: str, body: str, logfile: Path | None = None, enabled: bool = True) -> bool:
    """Show a Windows notification. Returns True when Windows accepted it."""
    if logfile is not None:
        try:
            with open(logfile, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {title}: {body}\n")
        except OSError:
            pass
    if not enabled or os.name != "nt":
        return False
    env = {**os.environ, "KINO_TITLE": title[:120], "KINO_BODY": body[:400], "KINO_APP": APP_ID}
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
                       env=env, capture_output=True, timeout=20, check=True)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.debug("toast failed: %s", e)
        return False
