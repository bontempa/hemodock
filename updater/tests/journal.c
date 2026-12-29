// Only real filesystem operations on a disposable directory; no engine calls.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

int32_t hdu_lock(const uint8_t *, size_t);
int32_t hdu_record(const uint8_t *, size_t, int32_t);
int __real_fsync(int);

static int fault;
static const char replacing[] = "{\"event\":\"replacing\",\"target\":\"probe/web\",\"old\":\"old-id\",\"candidate\":\"new-id\"}\n";

int __wrap_fsync(int fd) {
    struct stat st;
    assert(!fstat(fd, &st));
    if (fault == 1 && S_ISREG(st.st_mode)) { errno = EIO; return -1; }
    int rc = __real_fsync(fd);
    if (fault == 2 && S_ISDIR(st.st_mode)) { assert(!rc); _exit(22); }
    return rc;
}

static int record(const char *s, int phase) {
    return hdu_record((const uint8_t *)s, strlen(s), phase);
}

static void run(const char *dir, int mode, int exit_code) {
    pid_t p = fork();
    assert(p >= 0);
    if (!p) {
        assert(!hdu_lock((const uint8_t *)dir, strlen(dir)));
        if (mode == 3) { assert(record("new session\n", 3) < 0); _exit(0); }
        assert(!record("apply\n", 3));
        fault = mode;
        if (mode == 1) { assert(record(replacing, 1) < 0); _exit(0); }
        assert(!record(replacing, 1));
        assert(!record("healthy\n", 2));
        _exit(0);
    }
    int status;
    assert(waitpid(p, &status, 0) == p && WIFEXITED(status) && WEXITSTATUS(status) == exit_code);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    char dir[1024], hold[1050];
    for (int mode = 2; mode >= 0; mode--) {
        assert(snprintf(dir, sizeof dir, "%s/%d", argv[1], mode) < (int)sizeof dir);
        assert(snprintf(hold, sizeof hold, "%s/pending", dir) < (int)sizeof hold);
        assert(!mkdir(dir, 0700));
        run(dir, mode, mode == 2 ? 22 : 0);
        if (mode != 2) { assert(access(hold, F_OK) && errno == ENOENT); continue; }
        run(dir, 3, 0);
        FILE *f = fopen(hold, "r");
        char line[256];
        assert(f && fgets(line, sizeof line, f) && !strcmp(line, "apply\n"));
        assert(fgets(line, sizeof line, f) && !strcmp(line, replacing));
        assert(!fclose(f));
    }
    puts("PASS updater hold: success clears, journal sync failure never holds, crash retains IDs and fences next run");
}
