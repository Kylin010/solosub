/* SoloSub's native macOS entry point. Embed the bundled Python in the .app
   process so macOS uses its application identity and microphone permission. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>
#include <stdint.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
extern int _NSGetExecutablePath(char *, uint32_t *);

static void checked(PyStatus status) {
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
}

int main(int argc, char **argv) {
    /* Isolated CPython leaves signal handlers alone. Report EPIPE to the
       writer instead of terminating the entire app when a peer disconnects. */
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) return 70;
    char exe[PATH_MAX], root[PATH_MAX], home[PATH_MAX], python[PATH_MAX];
    uint32_t len = sizeof(exe);
    if (_NSGetExecutablePath(exe, &len) || !realpath(exe, root)) return 70;
    char *tail = strrchr(root, '/');
    if (!tail) return 70;
    *tail = '\0';
    if (snprintf(home, sizeof(home), "%s/../Resources/python", root) >= sizeof(home)
        || snprintf(python, sizeof(python), "%s/bin/python3.12", home) >= sizeof(python))
        return 70;
    PyPreConfig pre;
    PyPreConfig_InitIsolatedConfig(&pre);
    pre.utf8_mode = 1;
    checked(Py_PreInitialize(&pre));
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.parse_argv = 0;
    config.write_bytecode = 0;
    config.user_site_directory = 0;
    checked(PyConfig_SetBytesArgv(&config, argc, argv));
    checked(PyConfig_SetBytesString(&config, &config.home, home));
    checked(PyConfig_SetBytesString(&config, &config.program_name, python));
    checked(PyConfig_SetBytesString(&config, &config.executable, python));
    checked(PyConfig_SetString(&config, &config.run_command,
        L"import os,sys; sys.path.insert(0,os.path.join(os.path.dirname(os.path.realpath(sys.prefix)), 'app'));"
        L"from solosub.desktop import main; sys.exit(main(sys.argv[1:]))\n"));
    checked(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    return Py_RunMain();
}
