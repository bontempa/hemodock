// Fs.write_all may split a line on a short write. Do not issue a second
// write that could land after a different process's event.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int32_t hemodock_append(const uint8_t *dir, size_t len,
                        const uint8_t *line, size_t size) {
    char path[4096];
    if (!len || len >= sizeof path || memchr(dir, 0, len) || !size || size > 4096)
        return -1;
    memcpy(path, dir, len);
    path[len] = 0;
    int parent = open(path, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC | O_RDONLY);
    if (parent < 0) return -1;
    int fd = openat(parent, "history.jsonl", O_WRONLY | O_APPEND | O_CREAT |
                    O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0600);
    close(parent);
    if (fd < 0) return -1;
    struct stat st;
    ssize_t n = -1;
    if (!fstat(fd, &st) && S_ISREG(st.st_mode) && !(st.st_mode & 0077) && st.st_nlink == 1) {
        do { n = write(fd, line, size); } while (n < 0 && errno == EINTR);
    }
    return close(fd) == 0 && n == (ssize_t)size ? 0 : -1;
}
// bsqlite expects a trusted directory and private, unaliased files. Never
// create a database in a shared state directory or follow sidecar links.
int32_t hemodock_projection(const uint8_t *dir, size_t len) {
    char path[4096];
    if (!len || len >= sizeof path || memchr(dir, 0, len)) return -1;
    memcpy(path, dir, len);
    path[len] = 0;
    int fd = open(path, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC | O_RDONLY);
    if (fd < 0) return -1;
    struct stat st;
    int ok = !fstat(fd, &st) && st.st_uid == geteuid() && !(st.st_mode & 0077);
    const char *files[] = {"history.db", "history.db-journal", "history.db-wal", "history.db-shm"};
    for (size_t i = 0; ok && i < sizeof files / sizeof *files; ++i) {
        if (fstatat(fd, files[i], &st, AT_SYMLINK_NOFOLLOW)) ok = errno == ENOENT;
        else ok = S_ISREG(st.st_mode) && st.st_uid == geteuid() && st.st_nlink == 1
                  && st.st_size <= 16777216;
    }
    close(fd);
    return ok ? 0 : -1;
}
