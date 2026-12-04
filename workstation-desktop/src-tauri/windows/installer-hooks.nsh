; Keep the official Tauri NSIS template. This small extension makes the
; desktop shortcut automatic for the interactive Chinese installer too.
!macro NSIS_HOOK_PREINSTALL
  ; Replace the versioned, application-managed backend as one unit so an
  ; upgrade cannot retain removed Python modules or retired model assets.
  ; Patient cases, reports and logs live outside $INSTDIR and are untouched.
  IfFileExists "$INSTDIR\medical-ai-workstation.exe" 0 managed_backend_cleanup_done
  RMDir /r "$INSTDIR\medical-ai-local-backend"
  RMDir /r "$INSTDIR\resources\backend"
  managed_backend_cleanup_done:
!macroend

!macro NSIS_HOOK_POSTINSTALL
  Call CreateOrUpdateDesktopShortcut
!macroend
