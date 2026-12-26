// Linux. One short directory lease per DB operation. No lock on the DB
// across Docker I/O: a shared seal lease only excludes operator recovery.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/openat2.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

// The CLI and poll loop are single-threaded, with no spawn during a DB call.
static mode_t saved_mask;
static int private_file(int fd, const char *name) {
    struct stat st;
    if (fstatat(fd, name, &st, AT_SYMLINK_NOFOLLOW)) return errno == ENOENT ? 0 : -1;
    return S_ISREG(st.st_mode) && st.st_uid == geteuid() && st.st_nlink == 1 &&
           (st.st_mode & 07777) == 0600 ? 1 : -1;
}

int32_t hemodock_lock(const uint8_t *dir, size_t len) {
    char path[4096];
    if (!len || len >= sizeof path || memchr(dir, 0, len)) return -1;
    memcpy(path, dir, len);
    path[len] = 0;
    struct open_how how = {.flags = O_DIRECTORY | O_CLOEXEC | O_RDONLY,
                           .resolve = RESOLVE_NO_SYMLINKS};
    int fd = syscall(SYS_openat2, AT_FDCWD, path, &how, sizeof how);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || st.st_uid != geteuid() || (st.st_mode & 07777) != 0700) goto fail;
    for (int i = 0; flock(fd, LOCK_EX | LOCK_NB); i++) {
        if (i >= 400 || errno != EWOULDBLOCK) goto fail;
        usleep(5000);
    }
    saved_mask = umask(0077);
    return fd;
fail:
    close(fd);
    return -1;
}

void hemodock_unlock(int32_t fd) {
    umask(saved_mask);
    close(fd);
}

// 0/1: first import without/with JSONL; 2: already authoritative. Don't
// open_rw a missing main file after cutover, or consume orphan sidecars.
int32_t hemodock_status(int32_t fd) {
    int db = private_file(fd, "actions.db");
    int seal = private_file(fd, "actions.sealed");
    if (db < 0 || db != seal) return -1;
    const char *scratch[] = {"actions.import", "actions.import-journal",
        "actions.import-wal", "actions.import-shm"};
    for (size_t i = 0; i < sizeof scratch / sizeof *scratch; i++)
        if (private_file(fd, scratch[i]) != 0) return -1;
    const char *side[] = {"actions.db-journal", "actions.db-wal", "actions.db-shm"};
    for (size_t i = 0; i < sizeof side / sizeof *side; i++) {
        int found = private_file(fd, side[i]);
        if (found < 0 || found > db) return -1;
    }
    return db ? 2 : private_file(fd, "history.jsonl");
}

int32_t hemodock_publish(int32_t fd) {
    if (private_file(fd, "actions.import") != 1 || private_file(fd, "actions.import-journal") ||
        private_file(fd, "actions.import-wal") || private_file(fd, "actions.import-shm")) return -1;
    int data = openat(fd, "actions.import", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (data < 0) return -1;
    int sync = fsync(data);
    if (close(data) || sync || renameat2(fd, "actions.import", fd, "actions.db", RENAME_NOREPLACE)
        || fsync(fd)) return -1;
    int seal = openat(fd, "actions.sealed", O_CREAT | O_EXCL | O_CLOEXEC | O_WRONLY, 0600);
    if (seal < 0) return -1;
    sync = fsync(seal);
    return close(seal) || sync || fsync(fd) ? -1 : 0;
}

int32_t hemodock_lease(int32_t fd, int32_t exclusive) {
    int lease = openat(fd, "actions.sealed", O_NOFOLLOW | O_CLOEXEC | O_RDONLY | O_NONBLOCK);
    if (lease < 0) return -1;
    if (!flock(lease, (exclusive ? LOCK_EX : LOCK_SH) | LOCK_NB)) return lease;
    close(lease);
    return -1;
}
void hemodock_release(int32_t fd) { close(fd); }
