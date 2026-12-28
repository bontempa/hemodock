// Synthetic Linux mount table, block device and Btrfs ioctl. Test link only.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <linux/btrfs.h>
#include <linux/magic.h>
#include <stdarg.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/vfs.h>

int32_t hdu_mount(const uint8_t *,size_t,const uint8_t *,size_t);
static int not_root, wrong_device, btrfs, switched, ioctl_failure, opens, closes;
static const char target[]="/fixture/data";
static const char uuid[]="00112233-4455-6677-8899-aabbccddeeff";

char *__wrap_realpath(const char *path,char *out) {
    assert(!strcmp(path,target));
    return strcpy(out,path);
}
int __wrap_open(const char *path,int flags,...) {
    assert(!strcmp(path,target) && flags==(O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC));
    opens++;
    return 42;
}
int __wrap_close(int fd) {
    assert(fd==42);
    closes++;
    return 0;
}
int __wrap_fstatfs(int fd,struct statfs *fs) {
    assert(fd==42);
    fs->f_type=btrfs ? BTRFS_SUPER_MAGIC : EXT4_SUPER_MAGIC;
    return 0;
}
int __wrap_ioctl(int fd,unsigned long request,...) {
    assert(fd==42 && request==BTRFS_IOC_FS_INFO && btrfs);
    if (ioctl_failure) return -1;
    va_list ap;
    va_start(ap,request);
    struct btrfs_ioctl_fs_info_args *info=va_arg(ap,struct btrfs_ioctl_fs_info_args *);
    va_end(ap);
    assert(!info->flags);
    for (unsigned i=0;i<sizeof info->fsid;i++) info->fsid[i]=i*17;
    return 0;
}
int __wrap_fstat(int fd,struct stat *st) {
    assert(fd==42 && !btrfs);
    st->st_dev=123;
    return 0;
}
int __wrap_stat(const char *path,struct stat *st) {
    assert(!btrfs && !strcmp(path,"/dev/disk/by-uuid/1234-abcd"));
    st->st_mode=S_IFBLK;
    st->st_rdev=wrong_device ? 124 : 123;
    return 0;
}
int __wrap_statx(int fd,const char *path,int flags,unsigned mask,struct statx *st) {
    assert(mask==(STATX_MNT_ID|STATX_INO));
    if (fd==42) assert(!*path && flags==AT_EMPTY_PATH);
    else assert(fd==AT_FDCWD && !strcmp(path,target) && flags==AT_SYMLINK_NOFOLLOW);
    st->stx_mask=mask;
    st->stx_ino=256;
    st->stx_mnt_id=switched && fd!=42 ? 3 : 2;
    st->stx_attributes_mask=STATX_ATTR_MOUNT_ROOT;
    st->stx_attributes=not_root ? 0 : STATX_ATTR_MOUNT_ROOT;
    return 0;
}
static int check(const char *id) {
    int result=hdu_mount((const uint8_t *)target,strlen(target),(const uint8_t *)id,strlen(id));
    assert(opens==closes);
    return result;
}
int main(void) {
    assert(!check("1234-abcd"));
    not_root=1;
    assert(check("1234-abcd"));
    not_root=0;
    wrong_device=1;
    assert(check("1234-abcd"));
    btrfs=1;
    assert(!check(uuid));
    assert(check("00112233-4455-6677-8899-aabbccddeef0"));
    assert(check("1234-abcd"));
    switched=1;
    assert(check(uuid));
    switched=0;
    ioctl_failure=1;
    assert(check(uuid));
    ioctl_failure=0;
    not_root=1;
    assert(check(uuid));
    return 0;
}
