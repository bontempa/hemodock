// Linux descriptor/process adapters; admission and completion policy is in Blood.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/openat2.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <unistd.h>
#include <zlib.h>

int32_t hd_x_peek(int fd, uint8_t *p, size_t n) { return recv(fd,p,n,MSG_PEEK | MSG_DONTWAIT); }
int32_t hd_x_copy(int fd) { return fcntl(fd,F_DUPFD_CLOEXEC,3); }
int32_t hd_x_inherit(int fd) { return fcntl(fd,F_SETFD,0); }
void hd_x_close(int fd) { if (fd >= 0) close(fd); }
int32_t hd_x_parent(void) { return getpid(); }
int32_t hd_x_ppid(void) { return getppid(); }
int32_t hd_x_pdeath(void) { return prctl(PR_SET_PDEATHSIG,SIGKILL); }
int32_t hd_x_cloexec(int fd) { return fcntl(fd,F_SETFD,FD_CLOEXEC); }
int32_t hd_x_block(int fd) { return fcntl(fd,F_SETFL,0); }
int32_t hd_x_timeout(int fd, int send, int idle) {
    struct timeval tv = { .tv_sec = idle };
    return setsockopt(fd,SOL_SOCKET,send ? SO_SNDTIMEO : SO_RCVTIMEO,&tv,sizeof tv);
}
int32_t hd_x_read(int fd, uint8_t *p, size_t n) { return read(fd,p,n); }
int32_t hd_x_write(int fd, const uint8_t *p, size_t n) { return write(fd,p,n); }

// Defensive C-string conversion at the ABI, including embedded NUL rejection.
static int path(char *out, const uint8_t *p, size_t n) {
    if (!n || n >= 4096 || memchr(p,0,n)) return -1;
    memcpy(out,p,n); out[n]=0;
    return 0;
}
int32_t hd_x_dir(const uint8_t *p, size_t n) {
    char name[4096];
    if (path(name,p,n)) return -1;
    struct open_how how = {.flags=O_DIRECTORY|O_CLOEXEC|O_RDONLY,.resolve=RESOLVE_NO_SYMLINKS};
    return syscall(SYS_openat2,AT_FDCWD,name,&how,sizeof how);
}
int32_t hd_x_mkdir(int dir, const uint8_t *p, size_t n) {
    char name[4096];
    if (path(name,p,n)) return -1;
    return mkdirat(dir,name,0700) ? (errno==EEXIST ? 1 : -1) : 0;
}
int32_t hd_x_open(int dir, const uint8_t *p, size_t n, int mode) {
    char name[4096];
    if (path(name,p,n)) return -1;
    int flags = O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK;
    switch (mode) {
        case 0: flags |= O_RDONLY; break;
        case 1: flags |= O_RDONLY|O_DIRECTORY; break;
        case 2: flags |= O_PATH|O_DIRECTORY; break;
        case 3: flags |= O_CREAT|O_RDWR; break;
        default: return -1;
    }
    return openat(dir,name,flags,0600);
}
int32_t hd_x_cwd(void) { return AT_FDCWD; }
// Facts from one descriptor snapshot: permission bits, file kind, owner match, link count == 1.
int32_t hd_x_meta(int fd) {
    struct stat st;
    if (fstat(fd,&st)) return -1;
    return (st.st_mode & 0777) | (S_ISDIR(st.st_mode) ? 512 : 0) |
        (S_ISREG(st.st_mode) ? 1024 : 0) | (st.st_uid == geteuid() ? 2048 : 0) |
        (st.st_nlink == 1 ? 4096 : 0);
}
uint64_t hd_x_space(int dir, int available) {
    struct statvfs fs;
    if (fstatvfs(dir,&fs)) return 0;
    return fs.f_frsize * (available ? fs.f_bavail : fs.f_blocks);
}
int32_t hd_x_temp(int dir) { return openat(dir,".",O_TMPFILE|O_RDWR|O_CLOEXEC,0600); }
int32_t hd_x_private(int fd) { return fchmod(fd,0600); }
int32_t hd_x_sync(int fd) { return fsync(fd); }
int32_t hd_x_link(int fd, int dir, const uint8_t *p, size_t n) {
    char name[4096];
    if (path(name,p,n)) return -1;
    if (linkat(fd,"",dir,name,AT_EMPTY_PATH)) return errno==EEXIST ? 1 : -1;
    return 0;
}
int32_t hd_x_lock(int fd) { return flock(fd,LOCK_EX|LOCK_NB); }
int64_t hd_x_size(int fd) {
    struct stat st;
    return fstat(fd,&st) ? -1 : st.st_size;
}
int32_t hd_x_at(int fd, uint64_t off, uint8_t *p, size_t n) { return pread(fd,p,n,off); }

// The opaque zlib stream owns no FD and keeps no borrowed input after a step.
uint64_t hd_x_zopen(void) {
    z_stream *z = calloc(1,sizeof *z);
    if (z && inflateInit2(z,31)!=Z_OK) { free(z); z=NULL; }
    return (uintptr_t)z;
}
void hd_x_zclose(uint64_t handle) {
    z_stream *z = (void *)(uintptr_t)handle;
    inflateEnd(z);
    free(z);
}
// Pack consumed and produced counts (16 bits each), and the stream-end flag.
int64_t hd_x_zstep(uint64_t handle, const uint8_t *p, size_t n) {
    z_stream *z = (void *)(uintptr_t)handle;
    unsigned char out[32768];
    if (n>32768) return -1;
    z->next_in=(Bytef *)p; z->avail_in=n;
    z->next_out=out; z->avail_out=sizeof out;
    int rc=inflate(z,Z_NO_FLUSH);
    int64_t got=(int64_t)(n-z->avail_in) | ((int64_t)(sizeof out-z->avail_out)<<16);
    z->next_in=NULL; z->next_out=NULL;
    if (rc==Z_STREAM_END) return got | (INT64_C(1)<<32);
    return rc==Z_OK ? got : got | (INT64_C(2)<<32);
}

int32_t hd_x_rewind(int fd) { return lseek(fd,0,SEEK_SET); }
int32_t hd_x_poll(int fd, int ms) {
    struct pollfd rx = {.fd=fd,.events=POLLIN};
    return poll(&rx,1,ms);
}
static char **unpack(const uint8_t *p, size_t len) {
    if (!len || p[len-1]) return NULL;
    size_t n=0;
    for (size_t i=0;i<len;i++) if (!p[i]) n++;
    char **v=calloc(n+1,sizeof *v);
    if (!v) return NULL;
    for (size_t i=0,j=0;i<len;i+=strlen((const char *)p+i)+1) v[j++]=(char *)p+i;
    return v;
}
// Worker only: fork/FD setup must stay together until exec. Binary stdout is a pipe.
int64_t hd_x_pipe(int input, const uint8_t *a, size_t al, const uint8_t *e, size_t el) {
    int f[2];
    if (pipe2(f,O_CLOEXEC)) return -1;
    pid_t parent=getpid(), pid=fork();
    if (!pid) {
        int null=open("/dev/null",O_RDWR);
        if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent || null<0 ||
            dup2(input<0?null:input,0)<0 || dup2(f[1],1)<0 || dup2(null,2)<0) _exit(126);
        close_range(3,~0U,0);
        char **args=unpack(a,al), **env=unpack(e,el);
        if (args && env) execvpe(args[0],args,env);
        _exit(127);
    }
    close(f[1]);
    if (pid<0) { close(f[0]); return -1; }
    return ((int64_t)pid<<32) | f[0];
}
// -2 means still running; a reaped/signalled or invalid child must not be killed.
int32_t hd_x_wait(int pid, int block) {
    if (pid<=0) return -1;
    int status, r;
    do { r=waitpid(pid,&status,block ? 0 : WNOHANG); } while (r<0 && errno==EINTR);
    if (!r) return -2;
    return r==pid && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}
int32_t hd_x_kill(int pid) { return pid>0 ? kill(pid,SIGKILL) : -1; }
