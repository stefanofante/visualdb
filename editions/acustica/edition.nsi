Unicode true
RequestExecutionLevel user
Name "DBVisual ACUSTICA"
VIProductVersion "${VERSION}"
VIAddVersionKey "ProductName" "DBVisual ACUSTICA"
VIAddVersionKey "FileDescription" "DBVisual ACUSTICA Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "DBVisual contributors"
OutFile "DBVisual-ACUSTICA-${VERSION}-r2-win-x64-setup.exe"
InstallDir "$LOCALAPPDATA\Programs\DBVisual-ACUSTICA"
SetCompressor lzma
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles
Section
SetOutPath "$INSTDIR"
RMDir /r "$INSTDIR\Lib\site-packages\dbvisual-1.2.3.0.dist-info"
File /r /x __pycache__ /x Uninstall.exe /x modelli.sql "payload\*"
CreateShortcut "$SMPROGRAMS\DBVisual ACUSTICA.lnk" "$INSTDIR\pythonw.exe" '"$INSTDIR\acustica.py"'
WriteUninstaller "$INSTDIR\Uninstall.exe"
WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\DBVisualAcustica" "DisplayName" "DBVisual ACUSTICA"
WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\DBVisualAcustica" "DisplayVersion" "${VERSION}-r2"
WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\DBVisualAcustica" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd
Section "Uninstall"
Delete "$SMPROGRAMS\DBVisual ACUSTICA.lnk"
DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\DBVisualAcustica"
RMDir /r "$INSTDIR"
SectionEnd
