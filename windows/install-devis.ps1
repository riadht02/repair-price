$ErrorActionPreference = 'Stop'
$appRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $appRoot '.venv\Scripts\pythonw.exe'
$icon = Join-Path $PSScriptRoot 'devis.ico'
if (-not (Test-Path -LiteralPath $python)) {
    throw "L'environnement STATION M est absent. Lancez Lancer-STATION-M.bat une première fois."
}

$data = Join-Path $appRoot 'data'
New-Item -ItemType Directory -Path $data -Force | Out-Null
$devis = Join-Path $data 'Devis.exe'
# A separate executable gives Windows a dedicated taskbar item and icon.
if (-not (Test-Path -LiteralPath $devis)) {
    $source = @'
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Devis
{
    private static void Main(string[] args)
    {
        string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        string script = Path.Combine(root, "windows", "devis.py");
        bool startup = args.Length == 1 && args[0] == "--startup";
        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = Path.Combine(root, ".venv", "Scripts", "pythonw.exe"),
                Arguments = "\"" + script + "\"" + (startup ? " --startup" : ""),
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true
            });
        }
        catch (Exception ex)
        {
            if (!startup)
                MessageBox.Show(ex.Message, "Devis - STATION M");
        }
    }
}
'@
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        Add-Type -TypeDefinition $source -ReferencedAssemblies 'System.Windows.Forms.dll' -OutputAssembly $devis `
            -OutputType WindowsApplication -CompilerOptions ('/win32icon:"{0}"' -f $icon)
    } else {
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
        $sourceFile = Join-Path $data 'devis-launcher.cs'
        try {
            Set-Content -LiteralPath $sourceFile -Value $source -Encoding utf8
            & $compiler /nologo /target:winexe /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$devis" $sourceFile
            if ($LASTEXITCODE -ne 0) { throw 'Impossible de compiler le lanceur Devis.' }
        } finally {
            Remove-Item -LiteralPath $sourceFile -ErrorAction SilentlyContinue
        }
    }
}

$shell = New-Object -ComObject WScript.Shell
function New-DevisShortcut {
    param([string]$Folder, [string]$Name, [string]$Option = '')
    $link = $shell.CreateShortcut((Join-Path $Folder "$Name.lnk"))
    $link.TargetPath = $devis
    $link.Arguments = $Option
    $link.WorkingDirectory = $appRoot
    $link.Description = 'Devis - STATION M'
    $link.IconLocation = "$icon,0"
    $link.Save()
}

New-DevisShortcut ([Environment]::GetFolderPath('Programs')) 'Devis'
New-DevisShortcut ([Environment]::GetFolderPath('DesktopDirectory')) 'Devis'
New-DevisShortcut ([Environment]::GetFolderPath('Startup')) 'STATION M - Démarrage' '--startup'
