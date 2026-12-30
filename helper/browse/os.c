// Linux descriptor primitives; protocol, version encoding and policy are in Blood.
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/xattr.h>
#include <unistd.h>

// Normalize errors for the wire without exposing paths or platform errno values.
static int err(void) {
    switch (errno) {
    case ENOENT: return -2;
    case EEXIST: return -3;
    case ENOTDIR: case ELOOP: return -4;
    default: return -1;
    }
}
static int leaf(char out[256], const uint8_t *p, size_t n) {
    if (!n || n > 255 || memchr(p, 0, n) || memchr(p, '/', n) ||
        (n == 1 && p[0] == '.') || (n == 2 && !memcmp(p,"..",2))) return -4;
    memcpy(out,p,n); out[n]=0; return 0;
}
static int status(int rc) { return rc < 0 ? err() : rc; }
static const int dir_flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC;
int hb_root(void) { return status(open(".",dir_flags)); }
int hb_dir(int d,const uint8_t *p,size_t n) {
    char s[256]; if (leaf(s,p,n)) return -4;
    return status(openat(d,s,dir_flags));
}
int hb_pin(int d,const uint8_t *p,size_t n) {
    char s[256]; if (leaf(s,p,n)) return -4;
    return status(openat(d,s,O_PATH|O_NOFOLLOW|O_CLOEXEC));
}
static void procpath(char p[64],int fd) { snprintf(p,64,"/proc/self/fd/%d",fd); }
int hb_reopen(int pin) {
    struct stat st; char p[64];
    if (fstat(pin,&st) || !S_ISREG(st.st_mode)) return -1;
    procpath(p,pin);
    return status(open(p,O_RDONLY|O_CLOEXEC));
}
// Explicit serialized ABI: ten little-endian unsigned words (two's complement
// for the three signed fields). Match every observation used by the version.
static void put64(uint8_t *p,uint64_t value) {
    for (unsigned i=0;i<8;i++) p[i]=(uint8_t)(value>>(8*i));
}
static void encode(const struct stat *s,uint8_t *out) {
    const uint64_t fields[] = { s->st_dev,s->st_ino,s->st_size,
        s->st_mtim.tv_sec,s->st_mtim.tv_nsec,s->st_ctim.tv_sec,s->st_ctim.tv_nsec,
        s->st_mode,s->st_uid,s->st_gid };
    for (size_t i=0;i<10;i++) put64(out+8*i,fields[i]);
}
int hb_stat(int fd,const uint8_t *p,size_t n,uint8_t *out,size_t cap) {
    struct stat st; char s[256];
    if (cap!=80) return -1;
    if (n) {
        if (leaf(s,p,n)) return -4;
        if (fstatat(fd,s,&st,AT_SYMLINK_NOFOLLOW)) return err();
    } else if (fstat(fd,&st)) return err();
    encode(&st,out); return 0;
}
static int unchanged(int d,const char *n,const uint8_t *expected,size_t len) {
    struct stat st; uint8_t out[80];
    if (len!=sizeof out) return -1;
    if (fstatat(d,n,&st,AT_SYMLINK_NOFOLLOW)) return errno==ENOENT ? -5 : err();
    encode(&st,out);
    return memcmp(out,expected,sizeof out) ? -5 : 0;
}
int hb_mkdir(int d,const uint8_t *p,size_t n,uint32_t mode) {
    char s[256]; if (leaf(s,p,n)) return -4;
    return status(mkdirat(d,s,mode));
}
int hb_rmdir(int d,const uint8_t *p,size_t n,int pin) {
    char s[256]; struct stat a,b;
    if (leaf(s,p,n)) return -4;
    if (fstat(pin,&a) || fstatat(d,s,&b,AT_SYMLINK_NOFOLLOW)) return err();
    if (a.st_dev!=b.st_dev || a.st_ino!=b.st_ino) return -5;
    return status(unlinkat(d,s,AT_REMOVEDIR));
}
int hb_unlink(int d,const uint8_t *p,size_t n,const uint8_t *expected,size_t len) {
    char s[256]; if (leaf(s,p,n)) return -4;
    int rc=unchanged(d,s,expected,len);
    return rc ? rc : status(unlinkat(d,s,0));
}
int hb_rename(int d,const uint8_t *p,size_t n,const uint8_t *q,size_t m,const uint8_t *expected,size_t len) {
    char s[256],t[256]; if (leaf(s,p,n) || leaf(t,q,m)) return -4;
    int rc=unchanged(d,s,expected,len);
    return rc ? rc : renameat2(d,s,d,t,RENAME_NOREPLACE) ? -3 : 0;
}
int hb_link(int f,int d,const uint8_t *p,size_t n) {
    char s[256],proc[64]; if (leaf(s,p,n)) return -4;
    procpath(proc,f);
    return status(linkat(AT_FDCWD,proc,d,s,AT_SYMLINK_FOLLOW));
}
int hb_cleanup(int d,const uint8_t *p,size_t n,int f) {
    char s[256]; struct stat a,b; if (leaf(s,p,n)) return -4;
    if (fstat(f,&a)) return err();
    if (fstatat(d,s,&b,AT_SYMLINK_NOFOLLOW)) return errno==ENOENT ? 0 : err();
    if (a.st_dev!=b.st_dev || a.st_ino!=b.st_ino) return -5;
    return status(unlinkat(d,s,0));
}
int hb_publish(int f,int d,const uint8_t *p,size_t n,const uint8_t *q,size_t m,const uint8_t *expected,size_t len) {
    char s[256],t[256]; struct stat a,b;
    if (leaf(s,p,n) || leaf(t,q,m) || !strcmp(s,t)) return -4;
    if (fstat(f,&a) || fstatat(d,s,&b,AT_SYMLINK_NOFOLLOW)) return err();
    if (a.st_dev!=b.st_dev || a.st_ino!=b.st_ino) return -5;
    if (!len) return renameat2(d,s,d,t,RENAME_NOREPLACE) ? -3 : 0;
    // There is no Linux inode-CAS rename. Keep this check adjacent to rename.
    int rc=unchanged(d,t,expected,len);
    return rc ? rc : status(renameat(d,s,d,t));
}
int hb_space(int d,uint8_t *out,size_t n) {
    struct statvfs s;
    if (n!=16 || fstatvfs(d,&s)) return -1;
    uint64_t total,available;
    if (__builtin_mul_overflow((uint64_t)s.f_blocks,(uint64_t)s.f_frsize,&total) ||
        __builtin_mul_overflow((uint64_t)s.f_bavail,(uint64_t)s.f_frsize,&available)) return -1;
    put64(out,total); put64(out+8,available); return 0;
}
int hb_temp(int d,uint32_t mode) { return status(openat(d,".",O_TMPFILE|O_WRONLY|O_CLOEXEC,mode)); }
int hb_attrs(int fd,uint8_t *out,size_t cap) { return status(flistxattr(fd,(char*)out,cap)); }
int hb_xcopy(int src,int dst,const uint8_t *p,size_t n) {
    char key[256]; uint8_t data[65536];
    if (!n || n>=sizeof key || memchr(p,0,n)) return -1;
    memcpy(key,p,n); key[n]=0;
    ssize_t size=fgetxattr(src,key,data,sizeof data);
    return size<0 ? -1 : fsetxattr(dst,key,data,(size_t)size,0);
}
int hb_chown(int f,uint32_t uid,uint32_t gid) { return status(fchown(f,uid,gid)); }
int hb_chmod(int f,uint32_t mode) { return status(fchmod(f,mode)); }
int hb_sync(int f) { return status(fsync(f)); }
int hb_readlink(int d,const uint8_t *p,size_t n,uint8_t *out,size_t cap) {
    char s[256]; if (leaf(s,p,n)) return -4;
    ssize_t got=readlinkat(d,s,(char*)out,cap);
    return got<0 ? err() : (size_t)got==cap ? -1 : (int)got;
}
uintptr_t hb_names_open(int d) {
    // A fresh open has its own directory offset; dup would share iteration.
    int f=openat(d,".",dir_flags);
    if (f<0) return 0;
    DIR *dir=fdopendir(f);
    if (!dir) close(f);
    return (uintptr_t)dir;
}
int hb_names_next(uintptr_t dir,uint8_t *out,size_t cap) {
    for (;;) {
        errno=0; struct dirent *e=readdir((DIR*)dir);
        if (!e) return errno ? -1 : 0;
        if (!strcmp(e->d_name,".") || !strcmp(e->d_name,"..")) continue;
        size_t n=strlen(e->d_name);
        if (n>cap) return -1;
        memcpy(out,e->d_name,n); return (int)n;
    }
}
void hb_names_close(uintptr_t dir) { closedir((DIR*)dir); }
static int read_some(int fd,uint8_t *out,size_t cap) {
    ssize_t n; do { n=read(fd,out,cap); } while (n<0 && errno==EINTR);
    return status((int)n);
}
int hb_read(int fd,uint8_t *out,size_t cap) {
    // One stream for JSON requests, upload bytes and archive replies. Read-ahead
    // belongs to stdin, so a command cannot swallow the following binary data.
    static uint8_t pending[8192];
    static size_t start,end;
    if (!cap) return 0;
    if (fd!=STDIN_FILENO || (start==end && cap>=sizeof pending)) return read_some(fd,out,cap);
    if (start==end) {
        int n=read_some(fd,pending,sizeof pending);
        if (n<=0) return n;
        start=0; end=(size_t)n;
    }
    size_t n=end-start<cap ? end-start : cap;
    memcpy(out,pending+start,n); start+=n;
    return (int)n;
}
int hb_write_all(int fd,const uint8_t *p,size_t n) {
    while (n) {
        ssize_t k=write(fd,p,n);
        if (k<0 && errno==EINTR) continue;
        if (k<=0) return -1;
        p+=k; n-=k;
    }
    return 0;
}
void hb_close(int fd) { close(fd); }
void hb_alarm(void) { alarm(900); }
