import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEP = ";" if os.name == "nt" else ":"

if os.name != "nt":
    raise SystemExit("Build the Windows .exe on a Windows PC by running BUILD_WINDOWS.bat.")

cmd = [
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
    "--onefile", "--windowed", "--name", "BudgetWise",
    "--add-data", f"public{SEP}public",
    "--add-data", f"rules.pl{SEP}.",
    "--add-data", f"prolog_driver.pl{SEP}.",
    "--collect-all", "webview",
    "--collect-all", "pyswip",
    "--hidden-import", "pyswip",
    "desktop.py",
]
print("Building BudgetWise.exe for Windows...")
subprocess.run(cmd, cwd=BASE_DIR, check=True)
print("\nDone! Your app is in the dist folder: dist\\BudgetWise.exe")
