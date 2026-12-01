/* Swale.exe - tiny GUI launcher for the Windows package.
 *
 * Layout:  <dir>\Swale.exe   <dir>\python\pythonw.exe   <dir>\bin\ffmpeg.exe ...
 * Runs:    <dir>\python\pythonw.exe -I -m swale [your arguments]
 * with <dir>\bin first on PATH (yt-dlp finds ffmpeg + deno there), SWALE_BIN and
 * SWALE_EXE set for Swale (desktop shortcut, tool lookup). No console window.
 * "Swale.exe --debug ..." uses python.exe in a console instead (same as Swale-debug.bat).
 * "Swale.exe --set-aumid <file.lnk>" stamps Swale's AppUserModelID on a shortcut (used by the
 * installer and by Swale's own "Create desktop shortcut"), so the taskbar groups the running
 * window with its pinned / Start-menu icon instead of showing a second, generic Python icon.
 * Waits for Swale and returns its exit code.
 */
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <wchar.h>
#include <objbase.h>
#include <shobjidl.h>
#include <propsys.h>
#include <propvarutil.h>

#define SWALE_AUMID L"Swale.MediaToolkit"     /* same as swale/platform/windows.py */

/* PKEY_AppUserModel_ID = {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}, 5 */
static const PROPERTYKEY SWALE_PKEY_AUMID = {
    {0x9F4C2855, 0x9F79, 0x4B39, {0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3}}, 5};

/* Write the AppUserModelID into an existing .lnk. Returns 0 on success. */
static int set_aumid(const wchar_t *lnk) {
    HRESULT hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (FAILED(hr)) return 2;
    int rc = 3;
    IShellLinkW *sl = NULL;
    if (SUCCEEDED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &IID_IShellLinkW, (void **)&sl))) {
        IPersistFile *pf = NULL;
        if (SUCCEEDED(sl->lpVtbl->QueryInterface(sl, &IID_IPersistFile, (void **)&pf))) {
            if (SUCCEEDED(pf->lpVtbl->Load(pf, lnk, STGM_READWRITE))) {
                IPropertyStore *ps = NULL;
                if (SUCCEEDED(sl->lpVtbl->QueryInterface(sl, &IID_IPropertyStore, (void **)&ps))) {
                    PROPVARIANT pv;
                    PropVariantInit(&pv);
                    pv.vt = VT_LPWSTR;
                    pv.pwszVal = (LPWSTR)CoTaskMemAlloc((wcslen(SWALE_AUMID) + 1) * sizeof(wchar_t));
                    if (pv.pwszVal) {
                        wcscpy(pv.pwszVal, SWALE_AUMID);
                        if (SUCCEEDED(ps->lpVtbl->SetValue(ps, &SWALE_PKEY_AUMID, &pv)) &&
                            SUCCEEDED(ps->lpVtbl->Commit(ps)) &&
                            SUCCEEDED(pf->lpVtbl->Save(pf, lnk, TRUE)))
                            rc = 0;
                        CoTaskMemFree(pv.pwszVal);
                    }
                    ps->lpVtbl->Release(ps);
                }
            }
            pf->lpVtbl->Release(pf);
        }
        sl->lpVtbl->Release(sl);
    }
    CoUninitialize();
    return rc;
}

#define BIG 32768

static void fail(const wchar_t *what, const wchar_t *path) {
    wchar_t msg[BIG];
    DWORD err = GetLastError();
    _snwprintf(msg, BIG, L"%ls\n\n%ls\n\n(Windows error %lu)\n\nTry reinstalling Swale.", what, path, err);
    msg[BIG - 1] = 0;
    MessageBoxW(NULL, msg, L"Swale", MB_OK | MB_ICONERROR);
}

/* Skip argv[0] in a raw command line (quoted or not), then the spaces after it. */
static const wchar_t *skip_arg0(const wchar_t *p) {
    if (*p == L'"') {
        p++;
        while (*p && *p != L'"') p++;
        if (*p) p++;
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

int WINAPI wWinMain(HINSTANCE hi, HINSTANCE hp, PWSTR cmdline, int show) {
    static wchar_t exe[BIG], dir[BIG], bin[BIG], py[BIG], cmd[BIG], path[BIG], newpath[BIG];
    (void)hi; (void)hp; (void)cmdline; (void)show;

    DWORD n = GetModuleFileNameW(NULL, exe, BIG);
    if (n == 0 || n >= BIG) { fail(L"Can't find Swale's own folder.", L""); return 1; }
    wcscpy(dir, exe);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;

    const wchar_t *args = skip_arg0(GetCommandLineW());
    if (wcsncmp(args, L"--set-aumid ", 12) == 0) {
        static wchar_t lnk[BIG];
        const wchar_t *p = args + 12;
        while (*p == L' ') p++;
        wcsncpy(lnk, *p == L'"' ? p + 1 : p, BIG - 1);
        lnk[BIG - 1] = 0;
        size_t len = wcslen(lnk);
        while (len && (lnk[len - 1] == L'"' || lnk[len - 1] == L' ')) lnk[--len] = 0;
        return set_aumid(lnk);
    }
    /* the launcher has no window, but keep the same identity for anything it shows (errors) */
    SetCurrentProcessExplicitAppUserModelID(SWALE_AUMID);
    int debug = 0;
    if (wcsncmp(args, L"--debug", 7) == 0 && (args[7] == 0 || args[7] == L' ')) {
        debug = 1;
        args += 7;
        while (*args == L' ') args++;
    }

    _snwprintf(bin, BIG, L"%ls\\bin", dir);
    _snwprintf(py, BIG, L"%ls\\python\\%ls", dir, debug ? L"python.exe" : L"pythonw.exe");
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES) {
        fail(L"Swale's Python is missing:", py);
        return 1;
    }

    DWORD plen = GetEnvironmentVariableW(L"PATH", path, BIG);
    if (plen >= BIG) plen = 0, path[0] = 0;
    _snwprintf(newpath, BIG, plen ? L"%ls;%ls" : L"%ls", bin, path);
    newpath[BIG - 1] = 0;
    SetEnvironmentVariableW(L"PATH", newpath);
    SetEnvironmentVariableW(L"SWALE_BIN", bin);
    SetEnvironmentVariableW(L"SWALE_EXE", exe);
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");

    _snwprintf(cmd, BIG, L"\"%ls\" -I -m swale %ls", py, args);
    cmd[BIG - 1] = 0;

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    ZeroMemory(&pi, sizeof pi);
    DWORD flags = debug ? CREATE_NEW_CONSOLE : 0;
    if (!CreateProcessW(py, cmd, NULL, NULL, FALSE, flags | CREATE_UNICODE_ENVIRONMENT, NULL, dir, &si, &pi)) {
        fail(L"Couldn't start Swale:", py);
        return 1;
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    return (int)code;
}
