param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("image", "report", "video", "assistant-report")]
    [string]$Mode,

    [Parameter(Mandatory = $true)]
    [string]$FilePath,

    [int]$TimeoutSeconds = 120
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
    throw "Test file does not exist: $FilePath"
}

Add-Type @"
using System;
using System.Runtime.InteropServices;

public static class AcceptanceNativeDialog {
    [StructLayout(LayoutKind.Sequential)]
    public struct Rect {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    public delegate bool EnumWindowsCallback(IntPtr window, IntPtr parameter);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string className, string windowName);

    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumWindowsCallback callback, IntPtr parameter);

    [DllImport("user32.dll")]
    public static extern bool EnumChildWindows(IntPtr parent, EnumWindowsCallback callback, IntPtr parameter);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowText(IntPtr window, System.Text.StringBuilder value, int length);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr window, System.Text.StringBuilder value, int length);

    [DllImport("user32.dll")]
    public static extern IntPtr GetDlgItem(IntPtr dialog, int itemId);

    [DllImport("user32.dll")]
    public static extern int GetDlgCtrlID(IntPtr window);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, string lParam);

    [DllImport("user32.dll")]
    public static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr window, int command);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr window);

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr window, out Rect rect);

    public static IntPtr FindFilePicker() {
        IntPtr match = IntPtr.Zero;
        long largestArea = 0;
        EnumWindows((window, parameter) => {
            var className = new System.Text.StringBuilder(64);
            GetClassName(window, className, className.Capacity);
            if (className.ToString() != "#32770") return true;

            var title = new System.Text.StringBuilder(256);
            GetWindowText(window, title, title.Capacity);
            if (!title.ToString().StartsWith("\u9009\u62e9")) return true;
            if (GetDlgItem(window, 1148) == IntPtr.Zero || GetDlgItem(window, 1) == IntPtr.Zero) return true;
            if (!IsWindowVisible(window)) return true;

            Rect rect;
            if (!GetWindowRect(window, out rect)) return true;
            long area = Math.Max(0, rect.Right - rect.Left) * (long)Math.Max(0, rect.Bottom - rect.Top);
            if (area > largestArea) {
                largestArea = area;
                match = window;
            }
            return true;
        }, IntPtr.Zero);
        return match;
    }

    public static void CloseStaleFilePickers() {
        EnumWindows((window, parameter) => {
            var className = new System.Text.StringBuilder(64);
            GetClassName(window, className, className.Capacity);
            if (className.ToString() != "#32770") return true;

            var title = new System.Text.StringBuilder(256);
            GetWindowText(window, title, title.Capacity);
            if (title.ToString().StartsWith("\u9009\u62e9") &&
                GetDlgItem(window, 1148) != IntPtr.Zero &&
                GetDlgItem(window, 1) != IntPtr.Zero) {
                PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);
            }
            return true;
        }, IntPtr.Zero);
    }

    public static IntPtr FindFileNameEdit(IntPtr dialog) {
        IntPtr match = IntPtr.Zero;
        EnumChildWindows(dialog, (window, parameter) => {
            var className = new System.Text.StringBuilder(64);
            GetClassName(window, className, className.Capacity);
            if (className.ToString() == "Edit" && GetDlgCtrlID(window) == 1148) {
                match = window;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return match;
    }
}
"@

[AcceptanceNativeDialog]::CloseStaleFilePickers()
Start-Sleep -Milliseconds 500

$workstation = Get-Process -Name "medical-ai-workstation" -ErrorAction Stop | Select-Object -First 1
if ($workstation.MainWindowHandle -eq [IntPtr]::Zero) {
    throw "The workstation window is not available."
}
[void][AcceptanceNativeDialog]::ShowWindow($workstation.MainWindowHandle, 9)
[void][AcceptanceNativeDialog]::SetForegroundWindow($workstation.MainWindowHandle)
Start-Sleep -Milliseconds 500

$helperLog = Join-Path $env:TEMP "medical-workstation-picker-$Mode.log"
$helperError = Join-Path $env:TEMP "medical-workstation-picker-$Mode.error.log"
Remove-Item -LiteralPath $helperLog, $helperError -Force -ErrorAction SilentlyContinue

$node = Start-Process -FilePath "node.exe" `
    -ArgumentList @("scripts/acceptance_open_native_picker.mjs", $Mode, ($TimeoutSeconds + 30).ToString()) `
    -WorkingDirectory (Split-Path -Parent $PSScriptRoot) `
    -WindowStyle Hidden `
    -RedirectStandardOutput $helperLog `
    -RedirectStandardError $helperError `
    -PassThru

try {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $dialog = [IntPtr]::Zero
    while ((Get-Date) -lt $deadline -and $dialog -eq [IntPtr]::Zero) {
        Start-Sleep -Milliseconds 250
        $dialog = [AcceptanceNativeDialog]::FindFilePicker()
    }

    if ($dialog -eq [IntPtr]::Zero) {
        $detail = if (Test-Path -LiteralPath $helperError) {
            Get-Content -LiteralPath $helperError -Raw
        } else {
            "No helper diagnostics were produced."
        }
        throw "Native picker did not open for mode '$Mode'. $detail"
    }

    $fileNameInput = [AcceptanceNativeDialog]::FindFileNameEdit($dialog)
    $openButton = [AcceptanceNativeDialog]::GetDlgItem($dialog, 1)
    if ($fileNameInput -eq [IntPtr]::Zero -or $openButton -eq [IntPtr]::Zero) {
        throw "Native picker controls were not found."
    }

    [void][AcceptanceNativeDialog]::SendMessage($fileNameInput, 0x000C, [IntPtr]::Zero, $FilePath)
    Start-Sleep -Milliseconds 250
    [void][AcceptanceNativeDialog]::SendMessage($openButton, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
    # Keep the CDP session alive until Tauri has returned the selected path
    # and React has entered the import workflow.
    Start-Sleep -Seconds 15

    [pscustomobject]@{
        Mode = $Mode
        File = $FilePath
        Picker = "Windows file picker"
        Selected = $true
    }
}
finally {
    if ($node -and -not $node.HasExited) {
        Stop-Process -Id $node.Id -Force -ErrorAction SilentlyContinue
    }
}
