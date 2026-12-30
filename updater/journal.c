#define _GNU_SOURCE
#include <dirent.h>
#include <stdlib.h>
#include <errno.h>
// Single process, single session. Descriptors close on exec and at exit.
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <linux/btrfs.h>
#include <linux/magic.h>
#include <sys/ioctl.h>
#include <sys/vfs.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static int dirfd_ = -1, logfd = -1;
static char session_name[128];
static DIR *status_dir;
static FILE *status_file;
static struct stat pending_stat;
static int pending_exists;
static int path_copy(char *s, const uint8_t *p, size_t n) {
    if (!n || n >= PATH_MAX || p[0] != '/' || memchr(p,0,n)) return -1;
    memcpy(s,p,n);
    s[n] = 0;
    return 0;
}
int32_t hdu_path(const uint8_t *p, size_t n) {
    char path[PATH_MAX];
    struct stat st;
    if (path_copy(path,p,n) || stat(path,&st)) return -1;
    return S_ISREG(st.st_mode) || S_ISDIR(st.st_mode) ? 0 : -1;
}
int32_t hdu_lock(const uint8_t *p, size_t n) {
    char path[PATH_MAX];
    struct stat st;
    struct timespec ts;
    if (path_copy(path,p,n)) return -1;
    dirfd_ = open(path,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if (dirfd_<0 || fstat(dirfd_,&st) || st.st_uid!=geteuid() || (st.st_mode&077)
        || flock(dirfd_,LOCK_EX|LOCK_NB) || clock_gettime(CLOCK_REALTIME,&ts)) return -1;
    snprintf(session_name,sizeof session_name,"session-%ld-%09ld-%ld.jsonl",(long)ts.tv_sec,ts.tv_nsec,(long)getpid());
    logfd = openat(dirfd_, session_name,O_CREAT|O_EXCL|O_APPEND|O_WRONLY|O_CLOEXEC,0600);
    if (logfd<0 || fsync(dirfd_)) return -1;
    return 0;
}
// A hard interruption during replacement blocks later runs pending operator review.
int32_t hdu_record(const uint8_t *p,size_t n,int32_t phase) {
    if (phase==3) {
        struct stat st;
        if (!fstatat(dirfd_,"pending",&st,AT_SYMLINK_NOFOLLOW) || errno!=ENOENT) return -1;
    }
    if (!n || write(logfd,p,n)!=(ssize_t)n || fsync(logfd)) return -1;
    // Publish a second name for the already durable receipt. A visible hold
    // always points to its own session, even if directory sync fails or we die.
    if (phase==1 && (linkat(dirfd_,session_name,dirfd_,"pending",0) || fsync(dirfd_))) return -1;
    if (phase==2 && (unlinkat(dirfd_,"pending",0) || fsync(dirfd_))) return -1;
    return 0;
}

// Take the same directory lock as the writer, without creating a receipt.
// Pin reads to that directory and do not change access times.
int32_t hdu_status_open(const uint8_t *p, size_t n) {
    char path[PATH_MAX];
    struct stat st;
    if (path_copy(path,p,n) || path[n-1]=='/') return -1;
    int fd=open(path,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NOATIME);
    if (fd<0) return -1;
    if (fstat(fd,&st) || st.st_uid!=geteuid() || (st.st_mode&077) || flock(fd,LOCK_SH|LOCK_NB)) {
        close(fd);
        return -1;
    }
    pending_exists=!fstatat(fd,"pending",&pending_stat,AT_SYMLINK_NOFOLLOW);
    if ((!pending_exists && errno!=ENOENT) || !(status_dir=fdopendir(fd))) {
        close(fd);
        return -1;
    }
    return pending_exists;
}

static int receipt_name(const char *name) {
    if (strncmp(name,"session-",8)) return 0;
    name+=8;
    for (int i=0; i<3; i++) {
        size_t len=strspn(name,"0123456789");
        if (!len) return 0;
        name+=len;
        if (i<2 && *name++!='-') return 0;
    }
    return !strcmp(name,".jsonl");
}

// Return the next basename and identify the pending link by inode, not age.
int32_t hdu_status_next(uint8_t *name, size_t cap, int32_t *pending) {
    if (status_file) { fclose(status_file); status_file=NULL; }
    for (;;) {
        errno=0;
        struct dirent *ent=readdir(status_dir);
        if (!ent) return errno ? -1 : 0;
        if (!receipt_name(ent->d_name)) continue;
        size_t len=strlen(ent->d_name);
        struct stat st, opened;
        int dir=dirfd(status_dir);
        if (len>cap || fstatat(dir,ent->d_name,&st,AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode)
            || st.st_uid!=geteuid() || (st.st_mode&077)) return -1;
        int fd=openat(dir,ent->d_name,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK|O_NOATIME);
        if (fd<0) return -1;
        if (fstat(fd,&opened) || !S_ISREG(opened.st_mode) || st.st_dev!=opened.st_dev || st.st_ino!=opened.st_ino
            || !(status_file=fdopen(fd,"r"))) {
            close(fd);
            return -1;
        }
        *pending=pending_exists && pending_stat.st_dev==st.st_dev && pending_stat.st_ino==st.st_ino;
        memcpy(name,ent->d_name,len);
        return (int32_t)len;
    }
}

// EOF is 0; an unterminated or overlong line is -2, a read failure is -1.
int32_t hdu_status_line(uint8_t *line, size_t cap) {
    for (size_t i=0; i<cap; i++) {
        int ch=getc(status_file);
        if (ch==EOF) return ferror(status_file) ? -1 : i ? -2 : 0;
        line[i]=(uint8_t)ch;
        if (ch=='\n') return (int32_t)i+1;
    }
    return -2;
}

// Btrfs subvolumes have synthetic st_dev numbers. Use the actual filesystem
// FSID (not the metadata or subvolume UUID), never a device-number fallback.
static int filesystem_matches(int fd, const uint8_t *uuid, size_t len) {
    struct statfs fs;
    if (fstatfs(fd,&fs)) return 0;
    if (fs.f_type==BTRFS_SUPER_MAGIC) {
        struct btrfs_ioctl_fs_info_args info={0};
        if (len!=36 || ioctl(fd,BTRFS_IOC_FS_INFO,&info)) return 0;
        const char hex[]="0123456789abcdef";
        char actual[36];
        size_t pos=0;
        _Static_assert(sizeof info.fsid==16,"unexpected btrfs FSID size");
        for (size_t i=0;i<sizeof info.fsid;i++) {
            if (i==4 || i==6 || i==8 || i==10) actual[pos++]='-';
            actual[pos++]=hex[info.fsid[i]>>4];
            actual[pos++]=hex[info.fsid[i]&15];
        }
        return !memcmp(actual,uuid,sizeof actual);
    }
    char device[PATH_MAX];
    struct stat disk, target;
    snprintf(device,sizeof device,"/dev/disk/by-uuid/%.*s",(int)len,(const char *)uuid);
    return !fstat(fd,&target) && !stat(device,&disk) && S_ISBLK(disk.st_mode)
           && disk.st_rdev==target.st_dev;
}

// Pin the exact directory through both checks. Require a kernel-confirmed
// mount root, then reject a path that changed while inspecting the descriptor.
int32_t hdu_mount(const uint8_t *p,size_t n,const uint8_t *u,size_t len) {
    char path[PATH_MAX], real[PATH_MAX];
    if (path_copy(path,p,n) || !realpath(path,real) || strcmp(real,path)
        || !len || len>128) return -1;
    for (size_t i=0; i<len; i++) {
        uint8_t c=u[i];
        if (!(c>='0' && c<='9') && !(c>='a' && c<='f') && !(c>='A' && c<='F') && c!='-') return -1;
    }
    int fd=open(path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return -1;
    struct statx pin={0}, visible={0};
    const unsigned mask=STATX_MNT_ID|STATX_INO;
    int ok=!statx(fd,"",AT_EMPTY_PATH,mask,&pin) && (pin.stx_mask&mask)==mask
        && (pin.stx_attributes_mask&STATX_ATTR_MOUNT_ROOT)
        && (pin.stx_attributes&STATX_ATTR_MOUNT_ROOT)
        && filesystem_matches(fd,u,len)
        && !statx(AT_FDCWD,path,AT_SYMLINK_NOFOLLOW,mask,&visible)
        && (visible.stx_mask&mask)==mask && visible.stx_mnt_id==pin.stx_mnt_id
        && visible.stx_ino==pin.stx_ino && (visible.stx_attributes&STATX_ATTR_MOUNT_ROOT);
    close(fd);
    return ok ? 0 : -1;
}
