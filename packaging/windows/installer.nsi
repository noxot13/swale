; Swale Windows installer (NSIS 3, Unicode).
;
;   makensis -DVERSION=0.3.0 -DSRCDIR=<staged Swale folder> -DOUTFILE=<setup.exe> installer.nsi
;
; * "Install for me only"  -> %LOCALAPPDATA%\Programs\Swale, no administrator prompt,
;                             Start menu + uninstall entry for this user (HKCU).
; * "Install for all users" -> C:\Program Files\Swale, asks for administrator rights
;                             (the installer restarts itself elevated), shared Start menu
;                             shortcut, uninstall entry in HKLM.
; * Optional Desktop shortcut - exactly one: on an upgrade the checkbox starts out the way
;   things are now (ticked only if a Swale shortcut is already on the Desktop), and a
;   duplicate on the other Desktop (yours vs. the shared one) is removed. Swale itself
;   no longer offers a second shortcut on its first start (0.5).
; Settings, downloads and add-ons are per Windows user (%APPDATA%\swale,
; %LOCALAPPDATA%\swale, Music / Videos) and are never touched by the (un)installer.
; Silent: Swale-...-setup.exe /S [/ALLUSERS | /CURRENTUSER] [/DESKTOP] [/D=C:\path]

Unicode true
ManifestDPIAware true
SetCompressor /SOLID /FINAL lzma
SetCompressorDictSize 128
RequestExecutionLevel user

!ifndef VERSION
  !error "pass -DVERSION=x.y.z"
!endif
!ifndef SRCDIR
  !error "pass -DSRCDIR=<staged Swale folder>"
!endif
!ifndef OUTFILE
  !define OUTFILE "Swale-${VERSION}-windows-x86_64-setup.exe"
!endif

!define APPNAME "Swale"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Swale"

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPNAME}"
BrandingText "${APPNAME} ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "${APPNAME} ${VERSION} Setup"
VIAddVersionKey "LegalCopyright" "MIT License"
VIAddVersionKey "CompanyName" "${APPNAME}"

!define MUI_ICON "${SRCDIR}\swale.ico"
!define MUI_UNICON "${SRCDIR}\swale.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\Swale.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Start Swale now"
!define MUI_FINISHPAGE_RUN_NOTCHECKED

Var AllUsers        ; 1 = all users (Program Files), 0 = just me
Var Upgrade         ; 1 = an earlier Swale is installed (keep its Desktop shortcut choice)
Var WantDesktop         ; 1 = create a Desktop shortcut
Var ModeFixed       ; 1 = mode given on the command line / after elevation: skip the page
Var RbMe
Var RbAll
Var CbDesktop

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${SRCDIR}\LICENSE.txt"
Page custom ModePageShow ModePageLeave
!define MUI_PAGE_CUSTOMFUNCTION_PRE DirPagePre
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; ---------------------------------------------------------------- helpers
!macro _IsAdmin _out
  UserInfo::GetAccountType
  Pop ${_out}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Swale needs 64-bit Windows 10 or 11."
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "Swale needs Windows 10 or 11."
    Abort
  ${EndIf}
  SetRegView 64
  StrCpy $AllUsers 0
  StrCpy $WantDesktop 1
  StrCpy $ModeFixed 0
  StrCpy $Upgrade 0
  ; Upgrade: start the Desktop checkbox the way it is now, so updating never adds a
  ; shortcut someone deleted (and never adds a second one).
  ReadRegStr $R2 HKCU "${UNINSTKEY}" "InstallLocation"
  ReadRegStr $R3 HKLM "${UNINSTKEY}" "InstallLocation"
  ${If} $R2 != ""
  ${OrIf} $R3 != ""
    StrCpy $Upgrade 1
    StrCpy $WantDesktop 0
    SetShellVarContext current
    ${If} ${FileExists} "$DESKTOP\Swale.lnk"
      StrCpy $WantDesktop 1
    ${EndIf}
    SetShellVarContext all
    ${If} ${FileExists} "$DESKTOP\Swale.lnk"
      StrCpy $WantDesktop 1
    ${EndIf}
    SetShellVarContext current
  ${EndIf}
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/ALLUSERS" $R1
  ${IfNot} ${Errors}
    StrCpy $AllUsers 1
    StrCpy $ModeFixed 1
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/CURRENTUSER" $R1
  ${IfNot} ${Errors}
    StrCpy $AllUsers 0
    StrCpy $ModeFixed 1
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/NODESKTOP" $R1
  ${IfNot} ${Errors}
    StrCpy $WantDesktop 0
  ${EndIf}
  ${If} ${Silent}
    ClearErrors
    ${GetOptions} $R0 "/DESKTOP" $R1
    ${If} ${Errors}
      StrCpy $WantDesktop 0           ; silent installs only add a Desktop icon when asked
    ${EndIf}
  ${EndIf}
  ${If} ${Silent}
  ${AndIf} $AllUsers == 1
    !insertmacro _IsAdmin $2
    ${If} $2 != "Admin"
      SetErrorLevel 740           ; ERROR_ELEVATION_REQUIRED
      Quit
    ${EndIf}
  ${EndIf}
  Call ApplyMode
FunctionEnd

Function ApplyMode
  ${If} $AllUsers == 1
    SetShellVarContext all
    StrCpy $INSTDIR "$PROGRAMFILES64\${APPNAME}"
  ${Else}
    SetShellVarContext current
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\${APPNAME}"
  ${EndIf}
FunctionEnd

; ---------------------------------------------------------------- mode page
Function ModePageShow
  ${If} $ModeFixed == 1
    Abort                         ; already decided (command line / elevated restart)
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Choose how to install Swale" "Just for you, or for everyone who uses this PC."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateRadioButton} 0 0u 100% 12u "Install for &me only (recommended - no administrator rights needed)"
  Pop $RbMe
  ${NSD_CreateLabel} 12u 13u -12u 18u "Goes to $LOCALAPPDATA\Programs\Swale. Only your Windows account gets the Start menu entry."
  Pop $0
  ${NSD_CreateRadioButton} 0 36u 100% 12u "Install for &all users (needs administrator rights)"
  Pop $RbAll
  ${NSD_CreateLabel} 12u 49u -12u 18u "Goes to $PROGRAMFILES64\Swale with a shared Start menu entry. Windows will ask for permission."
  Pop $0
  ${NSD_CreateCheckBox} 0 76u 100% 12u "Create a &Desktop shortcut"
  Pop $CbDesktop
  ${NSD_CreateLabel} 0 96u 100% 30u "Either way, every Windows user keeps their own Swale settings, add-ons and download folders (Music\Swale, Videos\Swale)."
  Pop $0
  ${If} $AllUsers == 1
    ${NSD_Check} $RbAll
  ${Else}
    ${NSD_Check} $RbMe
  ${EndIf}
  ${If} $WantDesktop == 1
    ${NSD_Check} $CbDesktop
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function ModePageLeave
  ${NSD_GetState} $RbAll $0
  ${NSD_GetState} $CbDesktop $1
  ${If} $1 == ${BST_CHECKED}
    StrCpy $WantDesktop 1
  ${Else}
    StrCpy $WantDesktop 0
  ${EndIf}
  ${If} $0 == ${BST_CHECKED}
    StrCpy $AllUsers 1
    !insertmacro _IsAdmin $2
    ${If} $2 != "Admin"
      ; Restart this installer elevated for the all-users install.
      ${If} $WantDesktop == 1
        StrCpy $3 "/ALLUSERS /DESKTOP"
      ${Else}
        StrCpy $3 "/ALLUSERS /NODESKTOP"
      ${EndIf}
      ClearErrors
      ExecShell "runas" "$EXEPATH" "$3"
      ${If} ${Errors}
        MessageBox MB_ICONEXCLAMATION "Swale needs administrator rights to install for all users. You can install it just for yourself instead."
        StrCpy $AllUsers 0
        Abort
      ${EndIf}
      Quit
    ${EndIf}
  ${Else}
    StrCpy $AllUsers 0
  ${EndIf}
  Call ApplyMode
FunctionEnd

Function DirPagePre
  ${If} $AllUsers == 1
  ${AndIf} $ModeFixed == 1
    !insertmacro _IsAdmin $2
    ${If} $2 != "Admin"
      MessageBox MB_ICONSTOP "Installing for all users needs administrator rights."
      Quit
    ${EndIf}
  ${EndIf}
FunctionEnd

; ---------------------------------------------------------------- install
Section "Swale" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  ; Replace an older copy cleanly (keeps nothing of the previous program files).
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\bin"
  File /r "${SRCDIR}\*.*"
  FileOpen $0 "$INSTDIR\install-mode.txt" w
  ${If} $AllUsers == 1
    FileWrite $0 "allusers"
  ${Else}
    FileWrite $0 "currentuser"
  ${EndIf}
  FileClose $0
  WriteUninstaller "$INSTDIR\Uninstall Swale.exe"

  CreateShortcut "$SMPROGRAMS\Swale.lnk" "$INSTDIR\Swale.exe" "" "$INSTDIR\swale.ico" 0 SW_SHOWNORMAL "" "Swale media toolkit"
  ; the taskbar groups Swale's window with this icon only when both carry the same AppUserModelID
  nsExec::Exec '"$INSTDIR\Swale.exe" --set-aumid "$SMPROGRAMS\Swale.lnk"'
  ${If} $WantDesktop == 1
    ; exactly one Desktop shortcut: drop a copy on the other Desktop first (e.g. one an older
    ; Swale made on your own Desktop, when this is an all-users install)
    ${If} $AllUsers == 1
      SetShellVarContext current
      Delete "$DESKTOP\Swale.lnk"
      SetShellVarContext all
      CreateShortcut "$DESKTOP\Swale.lnk" "$INSTDIR\Swale.exe" "" "$INSTDIR\swale.ico" 0 SW_SHOWNORMAL "" "Swale media toolkit"
      nsExec::Exec '"$INSTDIR\Swale.exe" --set-aumid "$DESKTOP\Swale.lnk"'
    ${Else}
      SetShellVarContext all
      StrCpy $9 "$DESKTOP\Swale.lnk"
      SetShellVarContext current
      ${If} ${FileExists} "$9"
        Delete "$9"             ; an older all-users shortcut (needs admin rights - may stay)
      ${EndIf}
      ${IfNot} ${FileExists} "$9"
        CreateShortcut "$DESKTOP\Swale.lnk" "$INSTDIR\Swale.exe" "" "$INSTDIR\swale.ico" 0 SW_SHOWNORMAL "" "Swale media toolkit"
        nsExec::Exec '"$INSTDIR\Swale.exe" --set-aumid "$DESKTOP\Swale.lnk"'
      ${EndIf}
    ${EndIf}
  ${EndIf}

  ${If} $AllUsers == 1
    StrCpy $1 "/ALLUSERS"
  ${Else}
    StrCpy $1 "/CURRENTUSER"
  ${EndIf}
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayName" "Swale ${VERSION}"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "Swale"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\swale.ico"
  WriteRegStr SHCTX "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr SHCTX "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall Swale.exe" $1'
  WriteRegStr SHCTX "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall Swale.exe" /S $1'
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $2 $3 $4
  IntFmt $2 "0x%08X" $2
  WriteRegDWORD SHCTX "${UNINSTKEY}" "EstimatedSize" "$2"
SectionEnd

; ---------------------------------------------------------------- uninstall
Function un.onInit
  SetRegView 64
  StrCpy $AllUsers 0
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/ALLUSERS" $R1
  ${IfNot} ${Errors}
    StrCpy $AllUsers 1
  ${ElseIf} ${FileExists} "$INSTDIR\install-mode.txt"
    FileOpen $0 "$INSTDIR\install-mode.txt" r
    FileRead $0 $1
    FileClose $0
    ${If} $1 == "allusers"
      StrCpy $AllUsers 1
    ${EndIf}
  ${EndIf}
  ${If} $AllUsers == 1
    !insertmacro _IsAdmin $2
    ${If} $2 != "Admin"
      ExecShell "runas" "$INSTDIR\Uninstall Swale.exe" "/ALLUSERS"
      Quit
    ${EndIf}
    SetShellVarContext all
  ${Else}
    SetShellVarContext current
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Delete "$SMPROGRAMS\Swale.lnk"
  Delete "$DESKTOP\Swale.lnk"
  DeleteRegKey SHCTX "${UNINSTKEY}"
  ; Only Swale's own program files - never settings, add-ons or downloads.
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\bin"
  Delete "$INSTDIR\Swale.exe"
  Delete "$INSTDIR\Swale-debug.bat"
  Delete "$INSTDIR\swale.ico"
  Delete "$INSTDIR\LICENSE.txt"
  Delete "$INSTDIR\THIRD-PARTY-NOTICES.txt"
  Delete "$INSTDIR\README.txt"
  Delete "$INSTDIR\install-mode.txt"
  Delete "$INSTDIR\Uninstall Swale.exe"
  RMDir "$INSTDIR"
SectionEnd
