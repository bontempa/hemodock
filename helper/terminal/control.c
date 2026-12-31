#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/magic.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

#define MAX_HELD 4096
#define MAX_ENV 2097152
#define MAX_REPLY 65536
#define MARKER_LEN 75 /* HD_SESSION= + 64 lowercase hex digits */

struct pin { int pid, fd, proc; };

/* Pure protocol decision in Blood. Only snapshot labels cross the boundary;
 * the pidfds, procfs handles and ownership checks stay here. */
extern int32_t hd_terminal_select_snapshot(const uint8_t *reply, size_t size,
                                           const int32_t *pids, size_t count,
                                           uint8_t *selected, size_t slots);

static int load(int dir, const char *name, char *buf, size_t size) {
    int fd = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    size_t used = 0;
    while (used < size) {
        ssize_t n = read(fd, buf + used, size - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { close(fd); return n == 0 ? (int)used : -1; }
        used += (size_t)n;
    }
    close(fd);
    return -1;
}

static bool same_user(int proc) {
    char status[8192];
    int n = load(proc, "status", status, sizeof(status)-1);
    if (n < 0) return false;
    status[n] = 0;
    const char *row = strstr(status, "\nUid:\t");
    unsigned r, e, s, fs;
    const uid_t uid = getuid();
    return uid == geteuid() && row && sscanf(row+6, "%u %u %u %u", &r, &e, &s, &fs) == 4 &&
           r == uid && e == uid && s == uid && fs == uid;
}

static bool safe_proc(int proc) {
    struct statfs st;
    if (getpid() <= 1 || fstatfs(proc, &st) || st.f_type != PROC_SUPER_MAGIC) return false;
    const char *expected = getenv("HD_PID_NS");
    char actual[80], status[8192], nsrow[80];
    ssize_t len = readlinkat(proc, "self/ns/pid", actual, sizeof(actual)-1);
    if (!expected || len <= 0) return false;
    actual[len] = 0;
    if (strcmp(actual, expected)) return false;
    /* Reject ancestor procfs and refuse to run without the security envelope. */
    int self = openat(proc, "self", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (self < 0) return false;
    int n = load(self, "status", status, sizeof(status)-1);
    close(self);
    if (n < 0) return false;
    status[n] = 0;
    snprintf(nsrow, sizeof(nsrow), "\nNSpid:\t%d\n", getpid());
    return strstr(status, nsrow) && strstr(status, "\nNoNewPrivs:\t1\n") &&
           strstr(status, "\nCapEff:\t0000000000000000\n") &&
           strstr(status, "\nCapPrm:\t0000000000000000\n") &&
           strstr(status, "\nCapBnd:\t0000000000000000\n");
}

static bool marked(int proc, const char *expected, char *buf) {
    int n = load(proc, "environ", buf, MAX_ENV+1);
    if (n <= 0 || buf[n-1]) return false;
    for (char *p = buf; p < buf+n; p += strlen(p)+1) {
        if (strlen(p) == MARKER_LEN && !memcmp(p, expected, MARKER_LEN)) return true;
    }
    return false;
}

static bool eligible(struct pin p, const char *marker, char *buf) {
    struct pollfd f = {.fd = p.fd, .events = POLLIN};
    return poll(&f, 1, 0) == 0 && same_user(p.proc) && marked(p.proc, marker, buf) &&
           poll(&f, 1, 0) == 0 && syscall(SYS_pidfd_send_signal, p.fd, 0, NULL, 0) == 0;
}

/* Parse only procfs directory entries, before any pidfd_open. */
static bool proc_pid(const char *s, int *pid) {
    if (*s < '1' || *s > '9') return false;
    int value = 0;
    while (*s) {
        int digit = *s++ - '0';
        if (digit < 0 || digit > 9 || value > (INT_MAX-digit)/10) return false;
        value = value*10 + digit;
    }
    *pid = value;
    return value > 1;
}

static bool read_selection(const int32_t *pids, size_t count, uint8_t *selected) {
    char reply[MAX_REPLY];
    size_t used = 0;
    /* Whole-operation alarm also bounds a blocked writer or procfs read. */
    alarm(5);
    while (used < sizeof(reply)) {
        char *chunk = reply+used;
        ssize_t n = read(STDIN_FILENO, chunk, sizeof(reply)-used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0 || memchr(chunk, 0, (size_t)n)) return false;
        used += (size_t)n;
        if (memchr(chunk, '\n', (size_t)n))
            return hd_terminal_select_snapshot((const uint8_t *)reply, used,
                                               pids, count, selected, count) == 0;
    }
    return false;
}

int32_t hd_terminal_control(const uint8_t *bytes, size_t size) {
    const char *marker = (const char *)bytes;
    if (size != MARKER_LEN || memcmp(marker, "HD_SESSION=", 11)) return -1;
    for (size_t i = 11; i < size; ++i)
        if (!memchr("0123456789abcdef", marker[i], 16)) return -1;
    alarm(5);
    DIR *d = opendir("/proc");
    if (!d) return -1;
    const int proc = dirfd(d);
    size_t count = 0;
    int32_t result = -1;
    struct pin *held = calloc(MAX_HELD, sizeof(*held));
    char *buf = malloc(MAX_ENV+1);
    if (!held || !buf || !safe_proc(proc)) goto out;
    /* Require pidfd support even when there are no matching candidates. */
    int self = (int)syscall(SYS_pidfd_open, getpid(), 0);
    if (self < 0) goto out;
    long supported = syscall(SYS_pidfd_send_signal, self, 0, NULL, 0);
    close(self);
    if (supported != 0) goto out;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(d);
        if (!entry) { if (errno) goto out; break; }
        struct pin p = {.proc = -1};
        if (!proc_pid(entry->d_name, &p.pid) || p.pid == getpid()) continue;
        /* Bind the signal target first; procfs reads and liveness checks never
         * re-open or identify a signal target by a numeric PID. */
        p.fd = (int)syscall(SYS_pidfd_open, p.pid, 0);
        if (p.fd < 0) { if (errno == ESRCH) continue; goto out; }
        p.proc = openat(proc, entry->d_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (p.proc >= 0 && eligible(p, marker, buf) && count < MAX_HELD) {
            held[count++] = p;
        } else {
            if (p.proc >= 0) close(p.proc);
            close(p.fd);
            if (count == MAX_HELD) goto out;
        }
    }
    int32_t pids[MAX_HELD];
    uint8_t selected[MAX_HELD] = {0};
    for (size_t i = 0; i < count; ++i) {
        pids[i] = held[i].pid;
        if (printf("%d\t%.*s\n", held[i].pid, MARKER_LEN, marker) < 0) goto out;
    }
    if (fputs(".\n", stdout) < 0 || fflush(stdout) || !read_selection(pids, count, selected)) goto out;
    for (size_t i = 0; i < count; ++i) {
        if (selected[i] == 1 && eligible(held[i], marker, buf))
            (void)syscall(SYS_pidfd_send_signal, held[i].fd, SIGKILL, NULL, 0);
    }
    result = 0;
out:
    for (size_t i = 0; i < count; ++i) { close(held[i].proc); close(held[i].fd); }
    free(held);
    free(buf);
    closedir(d);
    return result;
}
